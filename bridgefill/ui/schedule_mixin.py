"""排程掃描、總表選橋與監看時段輪詢 Mixin。"""
from datetime import datetime, time as dt_time
from pathlib import Path

from PySide6.QtCore import QDateTime, QTime, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTimeEdit,
    QVBoxLayout, QWidget,
)

from ..core.local_files import APP_DIR
from ..core.review import saved_sessions
from ..core.scheduler import (
    STATUS_AMBIGUOUS, STATUS_DONE, STATUS_DRIFT, STATUS_FAILED, STATUS_ICON, STATUS_LABEL, STATUS_SCANNING,
    STATUS_STABILIZING, STATUS_WAITING, FILL_DONE, FILL_FIELD_PENDING, FILL_MANUAL, disambiguate_bridge, display_township,
    field_pending_bridges, fill_status, load_list_bridges, page_fingerprint,
)
from ..site.pages import group_bridges, needs_choice, parse_history, parse_inspection, previous_inspection
from ..site.scan import Stopped, history_url, inventory_id
from ..site.session import LOGIN_URL
from . import theme
from .progress_ui import run_with_progress
from .fetcher import FetchError, SessionExpiredError
from .ui_constants import BridgeChoice, KEEP_ALIVE_SECONDS, SEARCH_URL, is_bridge_id, run_bg, split_names


class ScheduleMixin:
    def find_bridge(self, name, unattended=False, inventory_id='', township=''):
        """查詢一座橋：
        1. 若提供總表二代系統ID（inventory_id），優先以 ID 查並檢核是否標註「已拆除」；
        2. 否則以橋名查，再用 disambiguate_bridge 依「排除已拆除 → 鄉鎮市區 → 2年一檢週期（防改建新舊橋誤判）」分流；
        3. 仍無法確定時：排程模式（unattended）保守略過並標記需人工確認，互動模式彈出選單。"""
        target_id = str(inventory_id or '').strip()
        if target_id and target_id.isdigit():
            by_id = self.bridges_for(target_id)
            if by_id:
                res = disambiguate_bridge(by_id, wanted_name=name, inventory_id=target_id,
                                          township=township, current_year=int(self.this_year()))
                if res.bridge is not None and not res.ambiguous:
                    return res.bridge
                if unattended:
                    raise BridgeChoice(res.reason or res.warning or f'ID {target_id} 需人工確認', name or target_id, by_id)
                return self.choose_bridge(name or target_id, by_id)

        bridges = self.bridges_for(name)
        if not bridges:
            raise BridgeChoice(f'查無「{name}」的定期檢測資料', name, [])
        if not self.needs_pick(bridges, name):
            res = disambiguate_bridge(bridges, wanted_name=name, inventory_id=target_id,
                                      township=township, current_year=int(self.this_year()))
            if res.bridge is not None and not res.ambiguous:
                return res.bridge
            if unattended:
                raise BridgeChoice(res.reason or res.warning, name, bridges)
            return self.choose_bridge(name, bridges)

        res = disambiguate_bridge(bridges, wanted_name=name, inventory_id=target_id,
                                  township=township, current_year=int(self.this_year()))
        if res.bridge is not None and not res.ambiguous and (unattended or target_id or township or res.method == 'exclude_demolished'):
            self.log(f'自動分流「{name}」→ {res.bridge.name}（ID {res.bridge.inventory_id}）：{res.reason}')
            return res.bridge
        if unattended:
            raise BridgeChoice(res.reason or f'「{name}」查到 {len(bridges)} 座相似的橋，無法自動選擇（請人工確認）',
                               name, bridges)
        return self.choose_bridge(name, bridges)

    def bridges_for(self, text):
        """橋名 → 查詢結果中的橋；二代系統ID（純數字）→ 該 ID 的歷史定期檢測紀錄（只讀，不用查詢表單）。"""
        text = str(text or '').strip()
        if is_bridge_id(text):
            bridges = [b for b in group_bridges(parse_history(self.fetcher.get(history_url(text))))
                       if not b.inventory_id or b.inventory_id == text]
            for bridge in bridges:
                bridge.inventory_id = bridge.inventory_id or text
                bridge.name = bridge.name or next((r.bridge for r in bridge.records if r.bridge), '') or text
            return bridges[:1]
        return group_bridges(parse_history(self.fetcher.search(text)))

    @staticmethod
    def needs_pick(bridges, text):
        """用 ID 查到一座就直接使用；橋名照舊（只有一座且同名才直接使用）。"""
        if is_bridge_id(text):
            return len(bridges) != 1
        return needs_choice(bridges, text)

    def run_batch(self, names, unattended=False):
        """多座橋依序掃描（不需逐座確認；橋名需完全相同，相似時詢問或略過）。每座的結果存成掃描檔，
        之後從「歷史紀錄」逐座開啟審查。單座失敗不影響其他座。回傳 {橋名: 結果}。"""
        if self.busy:
            return {}
        results = {}
        self.log(f"開始{'排程' if unattended else '多橋'}掃描：{'、'.join(names)}")
        paused = False
        for number, name in enumerate(names, 1):
            if self.stop_requested:
                results[name] = '已停止'
                continue
            self.statusBar().showMessage(f'多橋掃描 {number}／{len(names)}：{name}')
            self.set_busy(True)
            try:
                bridge = self.find_bridge(name, unattended)
            except SessionExpiredError as error:
                self.pause_for_session_expired('batch_names', remaining=names[number - 1:], context=f'多橋掃描（剩餘 {len(names) - number + 1} 座）')
                paused = True
                break
            except (FetchError, PermissionError, ValueError) as error:
                self.log(f'多橋掃描：{name}：{error}')
                results[name] = f'失敗：{error}'
                continue
            finally:
                self.set_busy(False)
            if bridge is None:
                results[name] = '已取消'
                continue
            self.agency, self.place = bridge.agency or '', bridge.place or ''
            try:
                outcome = self.process_bridge(bridge, show=False)
            except SessionExpiredError:
                self.pause_for_session_expired('batch_names', remaining=names[number - 1:], context=f'多橋掃描（剩餘 {len(names) - number + 1} 座）')
                paused = True
                break
            results[name] = {'scanned': '已掃描', 'prebuilt': f'沒有{self.this_year()}年紀錄，前期已建檔',
                             'failed': '失敗（見紀錄）'}[outcome]
        if paused:
            return results
        summary = '、'.join(f'{k}：{v}' for k, v in results.items())
        self.log(f'多橋掃描完成：{summary}')
        self.statusBar().showMessage('多橋掃描完成', 8000)
        scanned = [n for n, v in results.items() if v == '已掃描']
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        first = next((i for i in sessions if scanned and i['bridge'] == scanned[0]), None)
        if first is not None:
            self.resume(first['path'])                 # 先打開第一座，其他從歷史紀錄開啟
        self.summary.setText(f'多橋掃描完成：{summary}。從「歷史紀錄」點選橋名開始審查。')
        if not unattended:
            QMessageBox.information(self, '多橋掃描', '多橋掃描完成：\n' + '\n'.join(f'・{k}：{v}' for k, v in results.items())
                                    + '\n\n第一座已開啟；其他從「歷史紀錄」點選開始審查。')
        return results

    def get_scheduled_bridges(self):
        """回傳目前排程掃描（模式 A 已加入清單＋模式 B 監看佇列）中的橋梁清單，供建立前期資料優先勾選。"""
        out, seen = [], set()
        for item in getattr(getattr(self, 'watch_queue', None), 'items', None) or ():
            key = (str(getattr(item, 'inventory_id', '') or '').strip(), str(getattr(item, 'name', '') or '').strip())
            if not any(key) or key in seen:
                continue
            seen.add(key)
            out.append({
                'sheet': getattr(item, 'sheet', '') or '',
                'township': display_township(getattr(item, 'sheet', '') or getattr(item, 'township', '') or ''),
                'serial': str(getattr(item, 'serial', '') or '').strip(),
                'name': str(getattr(item, 'name', '') or '').strip(),
                'inventory_id': str(getattr(item, 'inventory_id', '') or '').strip(),
                'spans': str(getattr(item, 'spans', '') or '').strip(),
                'source': '監看排程',
            })
        for e in getattr(self, '_schedule_mode_a_entries', None) or ():
            key = (str(e.get('inventory_id') or '').strip(), str(e.get('name') or '').strip())
            if not any(key) or key in seen:
                continue
            seen.add(key)
            out.append({
                'sheet': e.get('sheet', ''),
                'township': e.get('township') or display_township(e.get('sheet', '')),
                'serial': str(e.get('serial') or '').strip(),
                'name': str(e.get('name') or '').strip(),
                'inventory_id': str(e.get('inventory_id') or '').strip(),
                'spans': str(e.get('spans') or '').strip(),
                'source': '排程掃描',
            })
        return out

    def _read_bridge_catalog(self, use_cloud, client, local_path, force_refresh=False, parent=None):
        """讀取橋梁總表目錄；以彈窗進度條＋背景執行緒呼叫（Google 附 5 分鐘快取），避免畫面卡頓凍結。"""
        host = parent or self
        if not use_cloud:
            fname = Path(local_path).name if local_path else 'Excel 總表'
            return run_with_progress(
                host, '讀取橋梁總表', f'正在讀取本機總表「{fname}」…',
                load_list_bridges, local_path=local_path, google_client=None,
                detail='讀取各鄉鎮工作表與填報狀態，請稍候',
            )
        cache = self.__dict__.setdefault('_google_catalog_cache', {})
        url = getattr(client, 'url', '') or ''
        entry = cache.get(url)
        if not force_refresh and isinstance(entry, dict):
            age = (datetime.now() - entry['ts']).total_seconds()
            if age < 300:
                return entry['data']
        if hasattr(self, 'statusBar'):
            self.statusBar().showMessage('☁ 正在背景讀取 Google 試算表橋梁清單…')
        data = run_with_progress(
            host, '讀取 Google 試算表總表', '正在連線 Google 試算表讀取橋梁清單…',
            load_list_bridges, local_path=None, google_client=client,
            detail='第一次讀取約需數秒，完成後將自動快取 5 分鐘',
        )
        cache[url] = {'ts': datetime.now(), 'data': data}
        if hasattr(self, 'statusBar'):
            self.statusBar().showMessage(f"☁ 已載入 Google 試算表（共 {len(data.get('bridges') or [])} 座）", 4000)
        return data

    def pick_from_bridge_list(self, parent=None, single=False, title=None):
        """從橋梁總表（本機 .xlsx 或 Google 試算表）依鄉鎮工作表勾選／挑選橋梁（對齊表格版面）。
        single=True：單選模式（用於 ④ 基本照片、⑤ 下橋路徑），點選或雙擊即選取；
        single=False：多選模式（用於排程掃描），點選整列即可切換勾選。"""
        parent = parent or self
        use_cloud = getattr(self, 'list_mode_google', None) is not None and self.list_mode_google.isChecked()
        client = self.google_client() if use_cloud else None
        local_path = None if use_cloud else self.list_path()
        if use_cloud and client is None:
            QMessageBox.information(parent, '從橋梁總表選橋',
                                    '目前選擇「Google 試算表」，請先到「⑥ 橋梁總表」設定 Apps Script 網址與金鑰。')
            return []
        if not use_cloud and (not local_path or not Path(local_path).is_file()):
            chosen, _ = QFileDialog.getOpenFileName(parent, '選擇橋梁總表 Excel', str(APP_DIR), 'Excel 檔 (*.xlsx)')
            if not chosen:
                return []
            local_path = Path(chosen)
            self.remember_setting('list_path', str(local_path))
            self.refresh_list_status()

        def read_catalog(path_override=None, force_refresh=False):
            target = path_override if path_override is not None else local_path
            return self._read_bridge_catalog(use_cloud, client, target, force_refresh=force_refresh, parent=parent)

        try:
            catalog = read_catalog()
        except PermissionError:
            QMessageBox.warning(parent, '從橋梁總表選橋',
                                f'無法讀取總表：{Path(local_path).name}\n\n檔案目前正在 Excel 中開啟，請先關閉 Excel 後再試，'
                                '或到「⑥ 橋梁總表」改用 Google 試算表模式。')
            return []
        except Exception as error:
            QMessageBox.warning(parent, '從橋梁總表選橋', f'無法讀取橋梁總表：{error}')
            return []
        bridges = catalog.get('bridges') or []
        sheets = catalog.get('sheets') or []
        if not bridges:
            QMessageBox.information(parent, '從橋梁總表選橋', '總表中沒有讀到任何橋梁資料（工作表需有「橋梁名稱」欄）。')
            return []

        dlg = QDialog(parent)
        dlg.setWindowTitle(title or ('從橋梁總表選擇橋梁' if single else '從橋梁總表勾選橋梁（含鄉鎮、序號與二代系統ID）'))

        # ── 頂部整合篩選卡（來源＋鄉鎮＋關鍵字＋狀態收成一張卡片） ──
        header_card = QFrame()
        header_card.setObjectName('BasicBar')
        hc_lay = QVBoxLayout(header_card)
        hc_lay.setContentsMargins(12, 9, 12, 9)
        hc_lay.setSpacing(7)

        source_lbl = QLabel(
            '<b>總表來源</b>：Google 試算表（已啟用背景讀取與 5 分鐘快取）' if use_cloud else f'<b>總表來源</b>：{Path(local_path).name}'
        )
        source_lbl.setStyleSheet('color:#334155;')
        switch_file = QPushButton('換選總表…')
        switch_file.setVisible(not use_cloud)
        switch_file.setToolTip('切換其他本機 Excel 橋梁總表檔')
        refresh_cloud_btn = QPushButton('🔄 重新整理')
        refresh_cloud_btn.setVisible(use_cloud)
        refresh_cloud_btn.setToolTip('重新向 Google 試算表抓回最新進度與清單（不使用快取）')
        src_row = QHBoxLayout()
        src_row.setSpacing(8)
        src_row.addWidget(source_lbl, 1)
        src_row.addWidget(refresh_cloud_btn)
        src_row.addWidget(switch_file)
        hc_lay.addLayout(src_row)

        sheet_box = QComboBox()
        sheet_box.setMinimumWidth(130)
        search = QLineEdit()
        search.setPlaceholderText('搜尋序號、橋名、編號或二代系統 ID…')
        search.setClearButtonEnabled(True)
        only_undone = QCheckBox('只顯示尚未完成')
        only_undone.setChecked(not single)  # 排程預設只看未完成；單選照片／下橋路徑預設看全部橋梁
        only_undone.setToolTip('自動隱藏程式已完成、同事已手動填寫（橋名綠底／本期淨高／新增劣化）與已拆除／已改建／重複建檔／移交／已損毀或刪除線等免檢橋梁')
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(QLabel('鄉鎮工作表'))
        filter_row.addWidget(sheet_box)
        filter_row.addWidget(search, 1)
        filter_row.addWidget(only_undone)
        hc_lay.addLayout(filter_row)

        # ── 對齊式橋梁表格（鄉鎮｜序號｜橋梁名稱｜跨數｜二代系統 ID｜填報狀態） ──
        cols = (
            ('鄉鎮', '序號', '橋梁名稱', '跨數', '二代系統 ID', '填報狀態')
            if single else
            ('選取', '鄉鎮', '序號', '橋梁名稱', '跨數', '二代系統 ID', '填報狀態')
        )
        table = QTableWidget(0, len(cols))
        table.setHorizontalHeaderLabels(cols)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        hh = table.horizontalHeader()
        hh.setStretchLastSection(False)
        if single:
            hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(0, 90)
            table.setColumnWidth(1, 58)
            table.setColumnWidth(3, 68)
            table.setColumnWidth(4, 104)
            table.setColumnWidth(5, 104)
        else:
            hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
            hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(0, 48)
            table.setColumnWidth(1, 90)
            table.setColumnWidth(2, 58)
            table.setColumnWidth(4, 68)
            table.setColumnWidth(5, 104)
            table.setColumnWidth(6, 104)

        checked_keys = set()
        visible_entries = []
        state = {'bridges': bridges, 'sheets': sheets}
        bold_font = QFont()
        bold_font.setBold(True)

        def entry_key(entry):
            return (entry['sheet'], entry['name'], entry['inventory_id'])

        def populate_sheets():
            sheet_box.blockSignals(True)
            sheet_box.clear()
            sheet_box.addItem('全部工作表', '')
            for s in state['sheets']:
                sheet_box.addItem(display_township(s), s)
            if getattr(self, 'list_sheet', '') in state['sheets']:
                idx = sheet_box.findData(self.list_sheet)
                if idx >= 0:
                    sheet_box.setCurrentIndex(idx)
            sheet_box.blockSignals(False)

        def update_counts():
            total_vis = len(visible_entries)
            if single:
                row = table.currentRow()
                has_sel = 0 <= row < total_vis
                if has_sel:
                    e = visible_entries[row]
                    town = display_township(e['sheet'])
                    count_label.setText(f"已選取：{town}・{e['name']}｜顯示 {total_vis} 座")
                else:
                    count_label.setText(f'點選橋梁或雙擊直接選取｜目前顯示 {total_vis} 座')
                ok_btn.setText('確定選擇')
                ok_btn.setEnabled(has_sel)
                return
            n = len(checked_keys)
            count_label.setText(f'已勾選 {n} 座（目前顯示 {total_vis} 座）')
            ok_btn.setText(f'確定加入（{n} 座）' if n else '確定加入')
            ok_btn.setEnabled(n > 0)

        def rebuild():
            table.blockSignals(True)
            table.setRowCount(0)
            visible_entries.clear()
            sel_sheet = sheet_box.currentData() or ''
            kw = search.text().strip().lower()
            undone_only = only_undone.isChecked()
            for entry in state['bridges']:
                if sel_sheet and entry['sheet'] != sel_sheet:
                    continue
                if undone_only and (entry.get('done') or entry.get('exempt')):
                    continue
                town_text = entry.get('township') or display_township(entry['sheet'])
                serial_text = str(entry.get('serial') or '').strip()
                if kw and kw not in entry['name'].lower() and kw not in entry['inventory_id'].lower() \
                        and kw not in town_text.lower() and kw not in str(entry.get('code') or '').lower() \
                        and kw not in serial_text.lower():
                    continue
                visible_entries.append(entry)
            table.setRowCount(len(visible_entries))
            for r, entry in enumerate(visible_entries):
                c0 = 0
                if not single:
                    chk = QTableWidgetItem('')
                    chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                    chk.setCheckState(Qt.CheckState.Checked if entry_key(entry) in checked_keys else Qt.CheckState.Unchecked)
                    chk.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    table.setItem(r, 0, chk)
                    c0 = 1
                town_text = entry.get('township') or display_township(entry['sheet'])
                town_it = QTableWidgetItem(town_text or '—')
                town_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                serial_raw = str(entry.get('serial') or '').strip()
                serial_it = QTableWidgetItem(serial_raw or '—')
                serial_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not serial_raw:
                    serial_it.setForeground(QColor('#94a3b8'))
                name_it = QTableWidgetItem(entry['name'] or '—')
                name_it.setFont(bold_font)
                spans_raw = str(entry.get('spans') or '').strip()
                spans_label = f'{spans_raw} 跨' if spans_raw.isdigit() else (spans_raw or '—')
                spans_it = QTableWidgetItem(spans_label)
                spans_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not spans_raw:
                    spans_it.setForeground(QColor('#94a3b8'))
                id_it = QTableWidgetItem(entry['inventory_id'] or '無 ID')
                id_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not entry['inventory_id']:
                    id_it.setForeground(QColor('#94a3b8'))
                if entry.get('exempt'):
                    ex_label = entry.get('exempt_reason') or '免檢'
                    status_it = QTableWidgetItem(f'⊘ {ex_label}')
                    status_it.setForeground(QColor('#9ca3af'))
                    status_it.setToolTip(f'免檢／異動橋梁（{ex_label}）')
                elif fill_status(entry) == FILL_MANUAL:
                    status_it = QTableWidgetItem('✓ 同事已填')
                    status_it.setForeground(QColor('#0f766e'))
                    reason = entry.get('done_reason') or '已有本期資料'
                    status_it.setToolTip(f'同事手動填寫完成（判定依據：{reason}）')
                elif fill_status(entry) == FILL_DONE:
                    status_it = QTableWidgetItem('✓ 已完成')
                    status_it.setForeground(QColor('#1b5e20'))
                    status_it.setToolTip('程式已上傳完成（「系統填寫完成」已有日期）')
                elif fill_status(entry) == FILL_FIELD_PENDING:
                    status_it = QTableWidgetItem('已外業待填')
                    status_it.setForeground(QColor('#b45309'))
                    status_it.setToolTip(f"系統檢測完成日期 {entry.get('inspect_date')}：已檢測上傳到系統，總表尚未填寫"
                                         '（可用排程「模式 C」下載本期資料）')
                else:
                    status_it = QTableWidgetItem('未完成檢測')
                    status_it.setForeground(QColor('#64748b'))
                    status_it.setToolTip('總表沒有「系統檢測完成日期」（網站還沒有本期檢測，或尚未掃描網站檢測日期）')
                status_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(r, c0, town_it)
                table.setItem(r, c0 + 1, serial_it)
                table.setItem(r, c0 + 2, name_it)
                table.setItem(r, c0 + 3, spans_it)
                table.setItem(r, c0 + 4, id_it)
                table.setItem(r, c0 + 5, status_it)
                if not single:
                    paint_row_checked(r, entry_key(entry) in checked_keys)
            if single and visible_entries:
                table.selectRow(0)
            table.blockSignals(False)
            update_counts()

        def paint_row_checked(row_idx, is_checked):
            """點選／勾選橋梁列後立即變色高亮，一眼確認已選取。"""
            bg = QColor(theme.adapt_bg('#dbeafe')) if is_checked else QColor(0, 0, 0, 0)
            for c_i in range(table.columnCount()):
                cell_it = table.item(row_idx, c_i)
                if cell_it is not None:
                    cell_it.setBackground(bg)
            name_cell = table.item(row_idx, 3 if not single else 2)
            if name_cell is not None:
                name_cell.setForeground(
                    QColor(theme.adapt_fg('#00549e') if is_checked else theme.tokens()['text'])
                )

        def refresh_cloud_catalog():
            refresh_cloud_btn.setEnabled(False)
            refresh_cloud_btn.setText('讀取中…')
            try:
                new_cat = read_catalog(force_refresh=True)
            except Exception as error:
                QMessageBox.warning(dlg, '重新整理總表', f'無法讀取 Google 試算表：{error}')
                return
            finally:
                refresh_cloud_btn.setText('🔄 重新整理')
                refresh_cloud_btn.setEnabled(True)
            state['bridges'] = new_cat.get('bridges') or []
            state['sheets'] = new_cat.get('sheets') or []
            populate_sheets()
            rebuild()

        refresh_cloud_btn.clicked.connect(refresh_cloud_catalog)

        def change_excel():
            start = str(Path(local_path).parent if local_path else APP_DIR)
            chosen, _ = QFileDialog.getOpenFileName(dlg, '選擇橋梁總表 Excel', start, 'Excel 檔 (*.xlsx)')
            if not chosen:
                return
            try:
                new_cat = read_catalog(Path(chosen))
            except PermissionError:
                QMessageBox.warning(dlg, '換選總表', '該檔案正在 Excel 中開啟，請先關閉 Excel 後再試。')
                return
            except Exception as error:
                QMessageBox.warning(dlg, '換選總表', f'無法讀取：{error}')
                return
            if not new_cat.get('bridges'):
                QMessageBox.information(dlg, '換選總表', '該 Excel 中沒有讀到橋梁名稱欄位。')
                return
            self.remember_setting('list_path', str(chosen))
            self.refresh_list_status()
            state['bridges'] = new_cat['bridges']
            state['sheets'] = new_cat['sheets']
            checked_keys.clear()
            source_lbl.setText(f'<b>總表來源</b>：{Path(chosen).name}')
            populate_sheets()
            rebuild()

        def on_item_changed(item):
            if single or item.column() != 0:
                return
            r = item.row()
            if 0 <= r < len(visible_entries):
                k = entry_key(visible_entries[r])
                is_chk = item.checkState() == Qt.CheckState.Checked
                if is_chk:
                    checked_keys.add(k)
                else:
                    checked_keys.discard(k)
                table.blockSignals(True)
                paint_row_checked(r, is_chk)
                table.blockSignals(False)
                update_counts()

        def on_cell_clicked(row, col):
            if single:
                update_counts()
                return
            if col == 0:
                table.clearSelection()
                return  # 點勾選框本身已由 Qt 處理，避免雙重切換
            chk = table.item(row, 0)
            if chk is not None:
                chk.setCheckState(Qt.CheckState.Unchecked if chk.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)
            table.clearSelection()

        def on_double_clicked(row, _col):
            if 0 <= row < len(visible_entries):
                if single:
                    table.selectRow(row)
                    dlg.accept()
                else:
                    chk = table.item(row, 0)
                    if chk is not None and chk.checkState() != Qt.CheckState.Checked:
                        chk.setCheckState(Qt.CheckState.Checked)

        def select_visible(on):
            if single:
                return
            table.blockSignals(True)
            for r, entry in enumerate(visible_entries):
                chk = table.item(r, 0)
                if chk is not None:
                    chk.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                if on:
                    checked_keys.add(entry_key(entry))
                else:
                    checked_keys.discard(entry_key(entry))
                paint_row_checked(r, on)
            table.blockSignals(False)
            table.clearSelection()
            update_counts()

        table.itemChanged.connect(on_item_changed)
        table.cellClicked.connect(on_cell_clicked)
        table.cellDoubleClicked.connect(on_double_clicked)
        table.currentCellChanged.connect(lambda *_: update_counts() if single else None)
        sheet_box.currentIndexChanged.connect(lambda *_: rebuild())
        search.textChanged.connect(lambda *_: rebuild())
        only_undone.toggled.connect(lambda *_: rebuild())
        switch_file.clicked.connect(change_excel)

        # ── 單一整合底部動作列（取消雙重底列割裂感） ──
        sel_all, sel_none = QPushButton('全選可見'), QPushButton('取消全選')
        sel_all.clicked.connect(lambda: select_visible(True))
        sel_none.clicked.connect(lambda: select_visible(False))
        sel_all.setVisible(not single)
        sel_none.setVisible(not single)
        count_label = QLabel('')
        count_label.setStyleSheet('color:#00549e; font-weight:bold;')
        cancel_btn = QPushButton('取消')
        ok_btn = QPushButton('確定選擇' if single else '確定加入')
        theme.primary(ok_btn)
        ok_btn.clicked.connect(dlg.accept)
        cancel_btn.clicked.connect(dlg.reject)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(sel_all)
        footer.addWidget(sel_none)
        footer.addWidget(count_label, 1)
        footer.addWidget(cancel_btn)
        footer.addWidget(ok_btn)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(header_card)
        layout.addWidget(table, 1)
        layout.addLayout(footer)
        dlg.resize(760, 540)
        populate_sheets()
        rebuild()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return []
        if single:
            r = table.currentRow()
            return [visible_entries[r]] if 0 <= r < len(visible_entries) else []
        return [entry for entry in state['bridges'] if entry_key(entry) in checked_keys]

    def run_batch_entries(self, entries, unattended=False):
        """依總表勾選清單（含橋名、鄉鎮工作表、二代系統ID）依序掃描；自動防同名誤判並開啟第一座掃描結果。"""
        if self.busy or not entries:
            return {}
        results = {}
        labels = [str(e.get('name') or e.get('inventory_id') or '').strip() for e in entries]
        self.log(f"開始依總表掃描（{len(entries)} 座）：{'、'.join(labels)}")
        self.stop_requested = False
        prev_sheet = self.list_sheet
        paused = False
        retry_entries = []
        try:
            def _scan_one_pass(pass_entries, pass_tag=''):
                nonlocal paused
                pass_failed = []
                for number, entry in enumerate(pass_entries, 1):
                    name = str(entry.get('name') or entry.get('inventory_id') or '').strip()
                    inv = str(entry.get('inventory_id') or '').strip()
                    sheet = str(entry.get('sheet') or '').strip()
                    self.list_sheet = sheet
                    self._sheet_book = None
                    if self.stop_requested:
                        results[name] = '已停止'
                        continue
                    self.statusBar().showMessage(f'依總表掃描{pass_tag} {number}／{len(pass_entries)}：{name}')
                    self.set_busy(True)
                    try:
                        bridge = self.find_bridge(name, unattended=unattended, inventory_id=inv, township=sheet)
                    except SessionExpiredError:
                        self.pause_for_session_expired('batch_entries', remaining=pass_entries[number - 1:], context=f'依總表掃描（剩餘 {len(pass_entries) - number + 1} 座）')
                        paused = True
                        break
                    except FetchError as error:
                        self.log(f'依總表掃描{pass_tag}：{name} 連線逾時／失敗：{error}')
                        results[name] = f'失敗：{error}'
                        pass_failed.append(entry)
                        continue
                    except (PermissionError, ValueError) as error:
                        self.log(f'依總表掃描{pass_tag}：{name}：{error}')
                        results[name] = f'失敗：{error}'
                        continue
                    finally:
                        self.set_busy(False)
                    if bridge is None:
                        results[name] = '已取消'
                        continue
                    self.agency, self.place = bridge.agency or '', bridge.place or ''
                    try:
                        outcome = self.process_bridge(bridge, show=False, sheet=sheet or None)
                    except SessionExpiredError:
                        self.pause_for_session_expired('batch_entries', remaining=pass_entries[number - 1:], context=f'依總表掃描（剩餘 {len(pass_entries) - number + 1} 座）')
                        paused = True
                        break
                    b_label = bridge.name or name
                    if outcome == 'failed':
                        pass_failed.append(entry)
                    results[b_label] = {
                        'scanned': '已掃描',
                        'prebuilt': f'沒有{self.this_year()}年紀錄，前期已建檔',
                        'failed': '失敗（見紀錄）',
                    }[outcome]
                return pass_failed

            retry_entries = _scan_one_pass(entries)
            if retry_entries and not paused and not self.stop_requested:
                retry_names = '、'.join(str(e.get('name') or e.get('inventory_id') or '') for e in retry_entries)
                self.log(f'依總表掃描：有 {len(retry_entries)} 座連線逾時或失敗（{retry_names}），3 秒後自動進行尾段補掃…')
                if hasattr(self, 'fetcher') and hasattr(self.fetcher, 'pause'):
                    self.fetcher.pause(3000)
                retry_entries = _scan_one_pass(retry_entries, pass_tag='（自動重試）')
        finally:
            self.list_sheet = prev_sheet
        if paused:
            return results
        if retry_entries:
            self._schedule_mode_a_entries = list(retry_entries)
        summary = '、'.join(f'{k}：{v}' for k, v in results.items())
        self.log(f'依總表掃描完成：{summary}')
        self.statusBar().showMessage('依總表掃描完成', 8000)
        scanned = [n for n, v in results.items() if v == '已掃描']
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        first = next((i for i in sessions if scanned and i['bridge'] == scanned[0]), None)
        if first is not None:
            self.resume(first['path'])
        self.summary.setText(f'依總表掃描完成：{summary}。從「歷史紀錄」點選橋名開始審查。')
        theme.show_toast(self, f'✓ 依總表掃描完成（已掃描 {len(scanned)}/{len(entries)} 座）')
        if not unattended:
            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Icon.Warning if retry_entries else QMessageBox.Icon.Information)
            msg_box.setWindowTitle('依總表掃描完成')
            body = '依總表掃描完成：\n' + '\n'.join(f'・{k}：{v}' for k, v in results.items())
            if retry_entries:
                body += f'\n\n⚠ 經自動補掃後仍有 {len(retry_entries)} 座未完成（已自動保留於模式 A 清單，免重新挑橋）。'
            else:
                body += '\n\n第一座已自動開啟；其餘可從「歷史紀錄」點選開始核對。'
            msg_box.setText(body)
            retry_btn = msg_box.addButton(f'🔄 僅重掃失敗的 {len(retry_entries)} 座', QMessageBox.ButtonRole.AcceptRole) if retry_entries else None
            msg_box.addButton('關閉', QMessageBox.ButtonRole.RejectRole)
            msg_box.exec()
            if retry_btn is not None and msg_box.clickedButton() is retry_btn:
                return self.run_batch_entries(list(retry_entries), unattended=False)
        return results

    def schedule_dialog(self, initial_tab=0):
        """總表選橋與排程掃描（v4.6 合併視窗）：
        - 模式 A：依橋梁總表立即掃描（從 Excel／Google 總表勾選橋梁，帶入鄉鎮與二代系統ID防同名誤判，一鍵依序掃描）
        - 模式 B：監看時段自動輪詢（原模式 A：出外檢開啟時段輪詢＋上傳穩定緩衝＋立即掃描剩餘排程）
        - 模式 C：已完成本期檢測橋梁下載（總表有「系統檢測完成日期」但尚未填寫的橋；沒有前期一併下載前期）
        原舊模式 B（單次定時掃描）已移除。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('總表選橋與排程掃描')

        mode_tabs = QTabWidget()
        bold_font = QFont()
        bold_font.setBold(True)

        def style_table(tbl):
            tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
            tbl.setAlternatingRowColors(True)
            tbl.setShowGrid(False)
            tbl.verticalHeader().setVisible(False)
            tbl.verticalHeader().setDefaultSectionSize(32)
            tbl.horizontalHeader().setStretchLastSection(False)

        # ---------------- 模式 A：依橋梁總表立即掃描（對齊表格＋鄉鎮純文字＋跨數） ----------------
        tab_a = QWidget()
        la = QVBoxLayout(tab_a)
        la.setContentsMargins(12, 10, 12, 10)
        la.setSpacing(8)
        tip_a = QLabel('從本機 Excel 或 Google 試算表勾選今日橋梁（自動帶入鄉鎮、跨數與二代系統 ID 防同名誤判），勾選後直接依序掃描。')
        tip_a.setWordWrap(True)
        tip_a.setStyleSheet('color:#475569; font-size:9pt;')
        la.addWidget(tip_a)

        immediate_entries = list(getattr(self, '_schedule_mode_a_entries', None) or [])
        pick_a_btn = QPushButton('從橋梁總表勾選橋梁…')
        theme.primary(pick_a_btn)
        manual_a = QLineEdit()
        manual_a.setPlaceholderText('或手動輸入橋名／二代系統ID（以頓號分隔），按 Enter 加入…')
        manual_a.setFixedHeight(32)
        add_manual_a = QPushButton('加入清單')

        input_a_row = QHBoxLayout()
        input_a_row.setSpacing(6)
        input_a_row.addWidget(pick_a_btn)
        input_a_row.addWidget(manual_a, 1)
        input_a_row.addWidget(add_manual_a)
        la.addLayout(input_a_row)

        info_a_card = QFrame()
        info_a_card.setObjectName('BasicBar')
        ia_lay = QHBoxLayout(info_a_card)
        ia_lay.setContentsMargins(12, 7, 12, 7)
        count_a_lbl = QLabel('尚未選擇橋梁')
        count_a_lbl.setStyleSheet('color:#00549e; font-weight:bold;')
        hint_a_lbl = QLabel('有總表 ID 時會自動精準對應，不需逐座手動確認橋名（支援 Ctrl／Shift 多選移除）')
        hint_a_lbl.setStyleSheet('color:#64748b; font-size:8.8pt;')
        ia_lay.addWidget(count_a_lbl, 1)
        ia_lay.addWidget(hint_a_lbl)
        la.addWidget(info_a_card)

        list_a = QTableWidget(0, 6)
        list_a.setHorizontalHeaderLabels(('鄉鎮', '序號', '橋梁名稱', '跨數', '二代系統 ID', '總表狀態'))
        style_table(list_a)
        ha = list_a.horizontalHeader()
        ha.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        ha.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        ha.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        ha.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        ha.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        ha.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        list_a.setColumnWidth(0, 96)
        list_a.setColumnWidth(1, 56)
        list_a.setColumnWidth(3, 68)
        list_a.setColumnWidth(4, 106)
        list_a.setColumnWidth(5, 92)
        la.addWidget(list_a, 1)

        scan_a_btn = QPushButton('▶ 立即依序掃描（0 座）')
        theme.send(scan_a_btn)
        scan_a_btn.setEnabled(False)
        to_watch_btn = QPushButton('轉入模式 B 監看佇列 →')
        to_watch_btn.setEnabled(False)
        remove_a_btn = QPushButton('移除選取')
        clear_a_btn = QPushButton('全部清空')
        theme.danger(clear_a_btn)

        act_a_row = QHBoxLayout()
        act_a_row.setSpacing(6)
        act_a_row.addWidget(scan_a_btn)
        act_a_row.addWidget(to_watch_btn)
        act_a_row.addStretch()
        act_a_row.addWidget(remove_a_btn)
        act_a_row.addWidget(clear_a_btn)
        la.addLayout(act_a_row)

        # ---------------- 模式 B：監看時段自動輪詢（兩行清爽設定卡＋對齊狀態表格） ----------------
        tab_b = QWidget()
        lb = QVBoxLayout(tab_b)
        lb.setContentsMargins(12, 10, 12, 10)
        lb.setSpacing(8)
        tip_b = QLabel('出外檢時開啟監看：偵測到本期後改以 2 分鐘短間隔複查「主頁內容指紋」（含空殼保護，避免剛上傳到一半就被掃到）；'
                       '指紋連續穩定達緩衝時間才正式掃描。提早收工可按「▶ 立即掃描剩餘排程」。')
        tip_b.setWordWrap(True)
        tip_b.setStyleSheet('color:#475569; font-size:9pt;')
        lb.addWidget(tip_b)

        pick_b_btn = QPushButton('從橋梁總表勾選橋梁…')
        theme.primary(pick_b_btn)
        names_b = QLineEdit(self.bridge_name.text())
        names_b.setPlaceholderText('或手動輸入橋名／二代系統ID（以頓號分隔），按 Enter 加入監看…')
        names_b.setFixedHeight(32)
        add_watch_btn = QPushButton('加入監看')

        input_b_row = QHBoxLayout()
        input_b_row.setSpacing(6)
        input_b_row.addWidget(pick_b_btn)
        input_b_row.addWidget(names_b, 1)
        input_b_row.addWidget(add_watch_btn)
        lb.addLayout(input_b_row)

        cfg_b_card = QFrame()
        cfg_b_card.setObjectName('BasicBar')
        cb_outer = QVBoxLayout(cfg_b_card)
        cb_outer.setContentsMargins(12, 8, 12, 8)
        cb_outer.setSpacing(6)

        watch_enable = QCheckBox('啟用監看時段')
        watch_enable.setChecked(self.watch_queue.enabled or bool(self.watch_queue.items))
        start_edit = QTimeEdit(QTime(self.watch_queue.start_time.hour, self.watch_queue.start_time.minute))
        end_edit = QTimeEdit(QTime(self.watch_queue.end_time.hour, self.watch_queue.end_time.minute))
        start_edit.setDisplayFormat('HH:mm')
        end_edit.setDisplayFormat('HH:mm')
        interval_spin = QSpinBox()
        interval_spin.setRange(2, 60)
        interval_spin.setValue(self.watch_queue.interval_minutes)
        interval_spin.setSuffix(' 分鐘')
        stabilize_chk = QCheckBox('指紋穩定緩衝')
        stabilize_chk.setChecked(self.watch_queue.stabilize_minutes > 0)
        stabilize_chk.setToolTip('偵測到本期紀錄後，若尚無構件資料（空殼）或內容指紋仍在變動會持續等待，連續穩定達指定分鐘數才掃描')
        stabilize_spin = QSpinBox()
        stabilize_spin.setRange(1, 30)
        stabilize_spin.setValue(max(1, self.watch_queue.stabilize_minutes or 5))
        stabilize_spin.setSuffix(' 分鐘')
        alive = QCheckBox('每 30 分鐘保持登入')
        alive.setChecked(self.schedule_alive)

        # 第一列：輪詢時段與緩衝設定（留足間距不擁擠）
        w_row1 = QHBoxLayout()
        w_row1.setSpacing(8)
        w_row1.addWidget(watch_enable)
        w_row1.addWidget(QLabel('時段：'))
        w_row1.addWidget(start_edit)
        w_row1.addWidget(QLabel('～'))
        w_row1.addWidget(end_edit)
        w_row1.addSpacing(8)
        w_row1.addWidget(QLabel('每'))
        w_row1.addWidget(interval_spin)
        w_row1.addWidget(QLabel('輪詢'))
        w_row1.addSpacing(8)
        w_row1.addWidget(stabilize_chk)
        w_row1.addWidget(stabilize_spin)
        w_row1.addStretch()

        # 第二列：保持登入 ＋ 即時狀態統計摘要
        w_row2 = QHBoxLayout()
        w_row2.setSpacing(10)
        w_row2.addWidget(alive)
        w_row2.addStretch()
        watch_summary = QLabel('')
        watch_summary.setStyleSheet('color:#00549e; font-weight:bold;')
        w_row2.addWidget(watch_summary)

        cb_outer.addLayout(w_row1)
        cb_outer.addLayout(w_row2)
        lb.addWidget(cfg_b_card)

        watch_list = QTableWidget(0, 6)
        watch_list.setHorizontalHeaderLabels(('狀態', '鄉鎮', '橋梁名稱', '跨數', '二代系統 ID', '監看進度／說明'))
        style_table(watch_list)
        hb = watch_list.horizontalHeader()
        hb.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hb.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hb.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hb.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hb.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hb.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        watch_list.setColumnWidth(0, 110)
        watch_list.setColumnWidth(1, 128)
        watch_list.setColumnWidth(2, 130)
        watch_list.setColumnWidth(3, 66)
        watch_list.setColumnWidth(4, 96)
        lb.addWidget(watch_list, 1)

        run_now = QPushButton('▶ 立即掃描剩餘排程')
        theme.send(run_now)
        drift_btn = QPushButton('🔄 檢查已掃橋梁有無新上傳')
        drift_btn.setToolTip('針對已掃完的橋梁輕量比對網站最新指紋，若外檢後來有補傳缺失會自動標示提醒重掃')
        remove_b = QPushButton('移除選取')
        clear_b = QPushButton('全部清空')
        theme.danger(clear_b)
        manage_b = QHBoxLayout()
        manage_b.setSpacing(6)
        manage_b.addWidget(run_now)
        retry_failed_b = QPushButton('🔄 重試失敗項目')
        retry_failed_b.setToolTip('將連線逾時或失敗的監看項目重新排回等待佇列並立刻開始掃描')
        manage_b.addWidget(drift_btn)
        manage_b.addWidget(retry_failed_b)
        manage_b.addStretch()
        manage_b.addWidget(remove_b)
        manage_b.addWidget(clear_b)
        lb.addLayout(manage_b)

        # ---------------- 模式 C：已完成本期檢測橋梁下載（依總表「系統檢測完成日期」） ----------------
        tab_c, c_state = self._build_mode_c_tab(dialog, style_table, bold_font)

        mode_tabs.addTab(tab_a, '模式 A：依橋梁總表立即掃描')
        mode_tabs.addTab(tab_b, '模式 B：監看時段自動輪詢')
        mode_tabs.addTab(tab_c, '模式 C：已完成本期檢測橋梁下載')
        mode_tabs.setCurrentIndex(initial_tab if initial_tab in (1, 2) else 0)

        added_names = []
        run_action = {'mode': None, 'entries': []}

        def trigger_scan_c():
            chosen = c_state['chosen']()
            if not chosen:
                return
            run_action['mode'] = 'batch_c'
            run_action['entries'] = chosen
            dialog.accept()

        c_state['run_btn'].clicked.connect(trigger_scan_c)

        status_colors = {
            STATUS_WAITING: '#00549e',
            STATUS_STABILIZING: '#b45309',
            STATUS_SCANNING: '#0369a1',
            STATUS_DONE: '#1b5e20',
            STATUS_DRIFT: '#7c2d12',
            STATUS_AMBIGUOUS: '#b91c1c',
            STATUS_FAILED: '#b91c1c',
        }

        def fmt_spans(raw_spans):
            s = str(raw_spans or '').strip()
            return f'{s} 跨' if s.isdigit() else (s or '—')

        def refresh_a():
            self._schedule_mode_a_entries = list(immediate_entries)
            list_a.setRowCount(len(immediate_entries))
            for r, entry in enumerate(immediate_entries):
                town = entry.get('township') or display_township(entry.get('sheet', ''))
                town_it = QTableWidgetItem(town or '手動輸入')
                town_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not town:
                    town_it.setForeground(QColor('#94a3b8'))

                serial_raw = str(entry.get('serial') or '').strip()
                serial_it = QTableWidgetItem(serial_raw or '—')
                serial_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not serial_raw:
                    serial_it.setForeground(QColor('#94a3b8'))

                name_it = QTableWidgetItem(entry.get('name') or entry.get('inventory_id') or '—')
                name_it.setFont(bold_font)

                spans_raw = str(entry.get('spans') or '').strip()
                spans_it = QTableWidgetItem(fmt_spans(spans_raw))
                spans_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not spans_raw:
                    spans_it.setForeground(QColor('#94a3b8'))

                inv = str(entry.get('inventory_id') or '').strip()
                id_it = QTableWidgetItem(inv or '無 ID')
                id_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not inv:
                    id_it.setForeground(QColor('#94a3b8'))

                done = bool(entry.get('done'))
                st_it = QTableWidgetItem('✓ 已完成' if done else '待掃描')
                st_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                st_it.setForeground(QColor('#1b5e20') if done else QColor('#00549e'))

                list_a.setItem(r, 0, town_it)
                list_a.setItem(r, 1, serial_it)
                list_a.setItem(r, 2, name_it)
                list_a.setItem(r, 3, spans_it)
                list_a.setItem(r, 4, id_it)
                list_a.setItem(r, 5, st_it)

            n = len(immediate_entries)
            towns_seen = list(dict.fromkeys(
                (e.get('township') or display_township(e.get('sheet', '')))
                for e in immediate_entries if (e.get('township') or e.get('sheet'))
            ))
            town_info = f"（{'、'.join(towns_seen[:3])}{'…' if len(towns_seen) > 3 else ''}）" if towns_seen else ''
            count_a_lbl.setText(f'已選擇 {n} 座{town_info}' if n else '尚未選擇橋梁')
            scan_a_btn.setText(f'▶ 立即依序掃描（{n} 座）')
            scan_a_btn.setEnabled(n > 0)
            to_watch_btn.setEnabled(n > 0)
            remove_a_btn.setEnabled(n > 0)
            clear_a_btn.setEnabled(n > 0)

        def refresh_b():
            items = self.watch_queue.items
            watch_list.setRowCount(len(items))
            for r, item in enumerate(items):
                icon = STATUS_ICON.get(item.status, '•')
                label = STATUS_LABEL.get(item.status, item.status)
                st_it = QTableWidgetItem(f'{icon} {label}')
                st_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                st_it.setFont(bold_font)
                st_it.setForeground(QColor(status_colors.get(item.status, '#334155')))

                town = display_township(item.sheet)
                town_it = QTableWidgetItem(town or '手動輸入')
                town_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not town:
                    town_it.setForeground(QColor('#94a3b8'))

                name_it = QTableWidgetItem(item.name or item.inventory_id or '—')
                name_it.setFont(bold_font)

                spans_raw = str(getattr(item, 'spans', '') or '').strip()
                spans_it = QTableWidgetItem(fmt_spans(spans_raw))
                spans_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not spans_raw:
                    spans_it.setForeground(QColor('#94a3b8'))

                inv = str(item.inventory_id or '').strip()
                id_it = QTableWidgetItem(inv or '無 ID')
                id_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not inv:
                    id_it.setForeground(QColor('#94a3b8'))

                msg = str(item.message or '').strip()
                if msg == label:
                    msg = ''
                msg_it = QTableWidgetItem(msg or '—')
                msg_it.setForeground(QColor('#475569'))

                watch_list.setItem(r, 0, st_it)
                watch_list.setItem(r, 1, town_it)
                watch_list.setItem(r, 2, name_it)
                watch_list.setItem(r, 3, spans_it)
                watch_list.setItem(r, 4, id_it)
                watch_list.setItem(r, 5, msg_it)

            watch_summary.setText(self.watch_queue.status_summary() or '尚未加入監看橋梁')
            has_any = bool(self.schedules or self.watch_queue.items)
            remove_b.setEnabled(has_any)
            clear_b.setEnabled(has_any)
            run_now.setEnabled(bool(self.schedules or self.watch_queue.pending_items()))
            drift_btn.setEnabled(any(i.status == STATUS_DONE for i in self.watch_queue.items))
            retry_failed_b.setEnabled(any(i.status == STATUS_FAILED for i in self.watch_queue.items))

        def apply_watch_settings():
            st, et = start_edit.time(), end_edit.time()
            self.watch_queue.start_time = dt_time(st.hour(), st.minute())
            self.watch_queue.end_time = dt_time(et.hour(), et.minute())
            self.watch_queue.interval_minutes = interval_spin.value()
            self.watch_queue.stabilize_minutes = stabilize_spin.value() if stabilize_chk.isChecked() else 0
            self.watch_queue.enabled = watch_enable.isChecked()
            self.schedule_alive = alive.isChecked()
            if self.watch_queue.enabled and self.watch_queue.pending_items():
                self.last_alive = self.last_alive or QDateTime.currentDateTime()
                self.schedule_timer.start(30 * 1000)
            self.update_schedule_label()

        def merge_entries(target_list, new_entries):
            existing = {(e.get('sheet', ''), e.get('name', ''), e.get('inventory_id', '')) for e in target_list}
            for e in new_entries:
                key = (e.get('sheet', ''), e.get('name', ''), e.get('inventory_id', ''))
                if key not in existing:
                    existing.add(key)
                    target_list.append(dict(e))

        def pick_for_a():
            picked = self.pick_from_bridge_list(dialog)
            if not picked:
                return
            merge_entries(immediate_entries, picked)
            refresh_a()

        def add_manual_for_a():
            wanted = split_names(manual_a.text())
            if not wanted:
                return
            entries = [{'name': '' if is_bridge_id(w) else w,
                        'inventory_id': w if is_bridge_id(w) else '',
                        'sheet': '', 'done': False} for w in wanted]
            merge_entries(immediate_entries, entries)
            manual_a.clear()
            refresh_a()

        def remove_selected_a():
            rows = sorted({idx.row() for idx in list_a.selectionModel().selectedRows()}, reverse=True)
            if not rows and list_a.currentRow() >= 0:
                rows = [list_a.currentRow()]
            for row in rows:
                if 0 <= row < len(immediate_entries):
                    immediate_entries.pop(row)
            refresh_a()

        def move_a_to_watch():
            if not immediate_entries:
                return
            watch_enable.setChecked(True)
            new_items = self.watch_queue.add_items(immediate_entries)
            apply_watch_settings()
            for it in new_items:
                token = it.inventory_id or it.name
                if token and token not in added_names:
                    added_names.append(token)
            self.log(f"已轉入監看佇列 {len(new_items)} 座：{'、'.join(i.name for i in new_items)}")
            immediate_entries.clear()
            refresh_a()
            refresh_b()
            mode_tabs.setCurrentIndex(1)

        def trigger_scan_a():
            if not immediate_entries:
                return
            run_action['mode'] = 'batch_a'
            run_action['entries'] = list(immediate_entries)
            dialog.accept()

        def pick_and_add_b():
            picked = self.pick_from_bridge_list(dialog)
            if not picked:
                return
            watch_enable.setChecked(True)
            new_items = self.watch_queue.add_items(picked)
            apply_watch_settings()
            for it in new_items:
                token = it.inventory_id or it.name
                if token and token not in added_names:
                    added_names.append(token)
            self.log(f"已從橋梁總表加入監看佇列 {len(new_items)} 座：{'、'.join(i.name for i in new_items)}")
            refresh_b()

        def add_watch_manual_b():
            wanted = split_names(names_b.text())
            if not wanted:
                return
            watch_enable.setChecked(True)
            entries = [{'name': '' if is_bridge_id(w) else w, 'inventory_id': w if is_bridge_id(w) else ''} for w in wanted]
            self.watch_queue.add_items(entries)
            apply_watch_settings()
            added_names.extend(w for w in wanted if w not in added_names)
            names_b.clear()
            refresh_b()

        def remove_selected_b():
            rows = sorted({idx.row() for idx in watch_list.selectionModel().selectedRows()}, reverse=True)
            if not rows and watch_list.currentRow() >= 0:
                rows = [watch_list.currentRow()]
            for wrow in rows:
                if 0 <= wrow < len(self.watch_queue.items):
                    removed = self.watch_queue.remove_at(wrow)
                    if removed:
                        self.log(f'已從監看佇列移除：{removed.name}')
            self.update_schedule_label()
            refresh_b()

        def trigger_now_b():
            apply_watch_settings()
            run_action['mode'] = 'watch_now'
            dialog.accept()

        def trigger_drift_b():
            apply_watch_settings()
            run_action['mode'] = 'check_drift'
            dialog.accept()

        pick_a_btn.clicked.connect(pick_for_a)
        add_manual_a.clicked.connect(add_manual_for_a)
        manual_a.returnPressed.connect(add_manual_for_a)
        remove_a_btn.clicked.connect(remove_selected_a)
        clear_a_btn.clicked.connect(lambda: (immediate_entries.clear(), refresh_a()))
        to_watch_btn.clicked.connect(move_a_to_watch)
        scan_a_btn.clicked.connect(trigger_scan_a)

        pick_b_btn.clicked.connect(pick_and_add_b)
        add_watch_btn.clicked.connect(add_watch_manual_b)
        names_b.returnPressed.connect(add_watch_manual_b)
        remove_b.clicked.connect(remove_selected_b)
        clear_b.clicked.connect(lambda: (self.cancel_schedule(), refresh_b()))
        def trigger_retry_failed_b():
            cnt = self.watch_queue.retry_failed()
            if cnt:
                self.log(f'監看掃描：已將 {cnt} 座失敗項目重新排回監看佇列')
                apply_watch_settings()
                run_action['mode'] = 'watch_now'
                dialog.accept()

        run_now.clicked.connect(trigger_now_b)
        drift_btn.clicked.connect(trigger_drift_b)
        retry_failed_b.clicked.connect(trigger_retry_failed_b)
        for ctrl in (watch_enable, start_edit, end_edit, interval_spin, stabilize_chk, stabilize_spin, alive):
            if hasattr(ctrl, 'toggled'):
                ctrl.toggled.connect(lambda *_: apply_watch_settings())
            elif hasattr(ctrl, 'timeChanged'):
                ctrl.timeChanged.connect(lambda *_: apply_watch_settings())
            elif hasattr(ctrl, 'valueChanged'):
                ctrl.valueChanged.connect(lambda *_: apply_watch_settings())

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText('關閉')
        close.rejected.connect(dialog.reject)
        close.accepted.connect(dialog.accept)

        layout = QVBoxLayout(dialog)
        layout.addWidget(mode_tabs, 1)
        layout.addWidget(close)
        dialog.resize(840, 580)
        refresh_a()
        refresh_b()
        dialog.exec()
        apply_watch_settings()
        if run_action['mode'] == 'batch_a':
            self.run_batch_entries(run_action['entries'], unattended=False)
        elif run_action['mode'] == 'batch_c':
            self.log(f"模式 C：下載已完成本期檢測（總表尚未填寫）的橋 {len(run_action['entries'])} 座；沒有前期資料的會一併下載前期")
            self.run_batch_entries(run_action['entries'], unattended=False)
        elif run_action['mode'] == 'watch_now':
            self.run_remaining_schedule_now()
        elif run_action['mode'] == 'check_drift':
            self.check_watch_drift()
        elif added_names:
            targets = [n for n in added_names if n in self.schedule_names or any(
                (i.inventory_id or i.name) == n for i in self.watch_queue.items)]
            if targets:
                self.prescan_priors(targets)

    def _catalog_for_mode_c(self, parent):
        """模式 C 讀總表目錄（本機 Excel 或 Google 試算表，與「從橋梁總表勾選橋梁」同一來源）；讀不到回傳 None 並說明。"""
        use_cloud = getattr(self, 'list_mode_google', None) is not None and self.list_mode_google.isChecked()
        client = self.google_client() if use_cloud else None
        local_path = None if use_cloud else self.list_path()
        if (use_cloud and client is None) or (not use_cloud and (not local_path or not Path(local_path).is_file())):
            QMessageBox.information(parent, '模式 C', '請先到「工作進度溫度計」設定橋梁總表（本機 Excel 或 Google 試算表）。')
            return None
        try:
            return self._read_bridge_catalog(use_cloud, client, local_path, force_refresh=True, parent=parent)
        except PermissionError:
            QMessageBox.warning(parent, '模式 C', '總表檔正在 Excel 中開啟，請先關閉後再讀取。')
        except Exception as error:
            QMessageBox.warning(parent, '模式 C', f'無法讀取橋梁總表：{error}')
        return None

    def _build_mode_c_tab(self, dialog, style_table, bold_font):
        """模式 C 分頁：列出總表有「系統檢測完成日期」但還沒填寫完成（已外業待填）的橋，依總表工作表（鄉鎮）分類，
        與 scan／temp 資料夾的分類一致（{縣市政府}\\{總表名稱}\\{工作表}）；勾選後下載本期資料（沒有前期資料的一併下載前期）。
        只讀網站，不送出任何資料。回傳 (分頁, 狀態)。"""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        tip = QLabel('依橋梁總表「系統檢測完成日期」找出<b>已檢測上傳到系統、但總表還沒填寫完成</b>（已外業待填）的橋，'
                     '依總表工作表（鄉鎮）分類，下載的資料存到對應的 <code>scan／temp\\縣市政府\\總表\\工作表</code> 資料夾；'
                     '沒有前期資料的橋會一併下載前期。已下載過的橋預設不勾選。')
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#475569; font-size:9pt;')
        lay.addWidget(tip)
        load_btn = QPushButton('讀取總表（系統檢測完成日期）')
        theme.primary(load_btn)
        info = QLabel('尚未讀取總表')
        info.setStyleSheet('color:#00549e; font-weight:bold;')
        top = QHBoxLayout()
        top.addWidget(load_btn)
        top.addWidget(info, 1)
        lay.addLayout(top)
        sheet_box = QComboBox()
        sheet_box.setMinimumWidth(180)
        folder_lbl = QLabel('')
        folder_lbl.setStyleSheet('color:#64748b; font-size:8.8pt;')
        folder_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        filt = QHBoxLayout()
        filt.addWidget(QLabel('總表工作表'))
        filt.addWidget(sheet_box)
        filt.addWidget(folder_lbl, 1)
        lay.addLayout(filt)
        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(('選取', '工作表（鄉鎮）', '序號', '橋梁名稱', '跨數', '系統檢測完成日期', '本機'))
        style_table(table)
        hh = table.horizontalHeader()
        for col, width in ((0, 48), (1, 110), (2, 56), (4, 64), (5, 128), (6, 80)):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(col, width)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(table, 1)
        run_btn = QPushButton('▶ 下載本期資料（0 座）')
        theme.send(run_btn)
        run_btn.setEnabled(False)
        all_btn, new_btn, none_btn = QPushButton('全選（此工作表）'), QPushButton('只選未下載'), QPushButton('全不選')
        row = QHBoxLayout()
        row.addWidget(run_btn)
        row.addStretch()
        for b in (all_btn, new_btn, none_btn):
            row.addWidget(b)
        lay.addLayout(row)
        state = {'entries': [], 'visible': [], 'checked': set(), 'sheets': [], 'run_btn': run_btn}
        book = self.list_book_name() if hasattr(self, 'list_book_name') else ''

        def key(e):
            return (str(e.get('sheet') or ''), str(e.get('name') or ''), str(e.get('inventory_id') or ''))

        def downloaded_keys():
            """本機已下載：同總表（或舊版未分總表）、同橋名、同檢測日期的本期檔。"""
            return {(str(i.get('bridge') or ''), str(i.get('date') or ''))
                    for i in saved_sessions(self.scan_dir, self.review_dir) if str(i.get('book') or '') in (book, '')}

        def folder_text(sheet):
            county = str(getattr(self, 'login_agency', '') or '') or '{縣市政府}'
            parts = ['workspace\\temp', county] + ([book] if book else []) + [sheet or '{工作表}', 'now-brigdedata']
            return '存放：' + '\\'.join(parts)

        def update_count():
            n = len(state['checked'])
            run_btn.setText(f'▶ 下載本期資料（{n} 座）')
            run_btn.setEnabled(n > 0 and not self.busy)

        def rebuild():
            sel = sheet_box.currentData() or ''
            folder_lbl.setText(folder_text(sel) if sel else ('存放：依各橋工作表分到 workspace\\temp\\縣市政府\\'
                                                            + (f'{book}\\' if book else '') + '{工作表}'))
            visible = [e for e in state['entries'] if not sel or e.get('sheet') == sel]
            state['visible'] = visible
            table.blockSignals(True)
            table.setRowCount(len(visible))
            for r, e in enumerate(visible):
                got = e.get('_downloaded')
                chk = QTableWidgetItem('')
                chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                chk.setCheckState(Qt.CheckState.Checked if key(e) in state['checked'] else Qt.CheckState.Unchecked)
                cells = (e.get('township') or display_township(e.get('sheet', '')), str(e.get('serial') or ''),
                         e.get('name') or '', str(e.get('spans') or ''), str(e.get('inspect_date') or ''),
                         '已下載' if got else '未下載')
                table.setItem(r, 0, chk)
                for c, text in enumerate(cells, 1):
                    item = QTableWidgetItem(text or '—')
                    if c != 3:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c == 1:
                        item.setToolTip(f"總表工作表：{e.get('sheet', '')}")
                    if c == 3:
                        item.setFont(bold_font)
                    if c == 6:
                        item.setForeground(QColor('#64748b' if got else '#b45309'))
                    table.setItem(r, c, item)
            table.blockSignals(False)
            update_count()

        def load():
            catalog = self._catalog_for_mode_c(dialog)
            if catalog is None:
                return
            bridges = catalog.get('bridges') or []
            order = {s: i for i, s in enumerate(catalog.get('sheets') or [])}
            entries = [dict(e) for e in field_pending_bridges(bridges)]
            entries.sort(key=lambda e: (order.get(e.get('sheet'), len(order)), str(e.get('inspect_date') or ''),
                                        str(e.get('serial') or '').zfill(6)))      # 依總表工作表順序，再依檢測日期
            have = downloaded_keys()
            for e in entries:
                e['_downloaded'] = (str(e.get('name') or ''), str(e.get('inspect_date') or '')) in have
            state['entries'] = entries
            state['checked'] = {key(e) for e in entries if not e['_downloaded']}
            sheets = list(dict.fromkeys(e.get('sheet') or '' for e in entries))
            state['sheets'] = sheets
            sheet_box.blockSignals(True)
            sheet_box.clear()
            sheet_box.addItem(f'全部工作表（{len(entries)} 座）', '')
            for sh in sheets:
                count = sum(1 for e in entries if e.get('sheet') == sh)
                todo = sum(1 for e in entries if e.get('sheet') == sh and not e['_downloaded'])
                sheet_box.addItem(f'{sh or "未分工作表"}（{count} 座，未下載 {todo}）', sh)
            sheet_box.blockSignals(False)
            dated = sum(1 for b in bridges if str(b.get('inspect_date') or '').strip())
            if not dated:
                info.setText('總表還沒有「系統檢測完成日期」：請先在工作進度溫度計按「掃描網站檢測日期並更新總表」')
            else:
                info.setText(f'{book or "目前總表"}：已外業待填 {len(entries)} 座，分 {len(sheets)} 個工作表'
                             f'（總表有系統檢測完成日期 {dated} 座）')
            rebuild()

        def check(mode):
            for e in state['visible']:
                on = mode == 'all' or (mode == 'new' and not e.get('_downloaded'))
                (state['checked'].add if on else state['checked'].discard)(key(e))
            rebuild()

        def on_item(item):
            if item.column() != 0 or not (0 <= item.row() < len(state['visible'])):
                return
            k = key(state['visible'][item.row()])
            (state['checked'].add if item.checkState() == Qt.CheckState.Checked else state['checked'].discard)(k)
            update_count()

        def chosen():
            """勾選的橋（含其他工作表已勾選的），依總表工作表順序。"""
            return [{k: v for k, v in e.items() if not k.startswith('_')} for e in state['entries']
                    if key(e) in state['checked']]

        load_btn.clicked.connect(load)
        sheet_box.currentIndexChanged.connect(lambda *_: rebuild())
        all_btn.clicked.connect(lambda: check('all'))
        new_btn.clicked.connect(lambda: check('new'))
        none_btn.clicked.connect(lambda: check('none'))
        table.itemChanged.connect(on_item)
        state.update(chosen=chosen, load=load, table=table, info=info, sheet_box=sheet_box, folder=folder_lbl)
        return tab, state

    def set_schedule(self, names, when, keep_alive=True):
        """加入一筆排程（累加）：今天的時間已過則為明天；同一時間的排程合併橋名（不重複）。回傳是否加入。"""
        names = [n for n in dict.fromkeys(names) if n]
        if not names:
            return False
        now = QDateTime.currentDateTime()
        target = QDateTime(now.date(), when)
        if target <= now:
            target = target.addDays(1)
        same = next((job for job in self.schedules if job['at'] == target), None)
        if same is not None:
            same['names'] = list(dict.fromkeys(same['names'] + names))
        else:
            self.schedules.append({'at': target, 'names': names})
            self.schedules.sort(key=lambda job: job['at'].toMSecsSinceEpoch())
        self.schedule_alive = keep_alive
        self.last_alive = now
        self.schedule_timer.start(30 * 1000)
        self.update_schedule_label()
        self.log(f"加入排程：{target.toString('MM/dd HH:mm')} 掃描 {'、'.join(names)}")
        return True

    def pause_for_session_expired(self, kind, remaining=None, context=''):
        """批次或監看中途偵測到 BMS2 登入逾時：立刻暫停不將剩餘橋梁標記為失敗，保留續跑清單並自動載入登入頁。"""
        self._paused_session = {'kind': kind, 'remaining': list(remaining or []), 'context': context}
        if kind == 'watch':
            self.watch_queue.enabled = False
        self.log(f'⚠ BMS2 網站登入已逾時，已暫停{context or "批次作業"}（保留未完成項目，請重新登入後按「繼續剩餘排程」）')
        if hasattr(self, 'show_site'):
            self.show_site(True)
        if hasattr(self, 'view'):
            self.view.open(LOGIN_URL)
        self.run_schedule_now_btn.setText('▶ 重新登入後繼續剩餘排程')
        self.run_schedule_now_btn.setVisible(True)
        self.schedule_label.setText(f'⚠ 網站已登出，已暫停{context or "排程"}（請在左側重新登入後按右側繼續）')
        self.statusBar().showMessage('⚠ BMS2 網站已登出：已暫停排程並開啟登入頁，登入後請按右側「繼續剩餘排程」', 15000)
        theme.show_toast(self, '⚠ BMS2 登入逾時：已暫停排程，請重新登入後按右下繼續', kind='warn', ms=5000)

    def update_schedule_label(self):
        paused = getattr(self, '_paused_session', None)
        watch_pending = self.watch_queue.pending_items()
        has_active = bool(self.schedules or (self.watch_queue.enabled and watch_pending))
        if paused:
            self.run_schedule_now_btn.setText('▶ 重新登入後繼續剩餘排程')
            self.run_schedule_now_btn.setVisible(True)
            self.schedule_label.setText(f"⚠ 網站已登出，已暫停{paused.get('context') or '排程'}（重新登入後按右側繼續）")
            return
        self.run_schedule_now_btn.setText('▶ 立即掃描剩餘排程')
        self.run_schedule_now_btn.setVisible(bool(self.schedules or watch_pending))
        if not has_active and not self.watch_queue.items:
            self.schedule_timer.stop()
            self.schedule_label.setText('')
            return
        parts = []
        if self.watch_queue.items:
            st = self.watch_queue.start_time.strftime('%H:%M')
            et = self.watch_queue.end_time.strftime('%H:%M')
            parts.append(f"監看 {st}～{et}（{self.watch_queue.status_summary()}）")
        if self.schedules:
            parts.extend(f"{job['at'].toString('MM/dd HH:mm')} {'、'.join(job['names'])}" for job in self.schedules)
        if not has_active:
            self.schedule_timer.stop()
        self.schedule_label.setText('排程：' + '；'.join(parts) + ('（保持登入中）' if has_active and self.schedule_alive else ''))

    @property
    def schedule_names(self):
        """所有排程中的橋名（依時間先後）。"""
        return [name for job in self.schedules for name in job['names']]

    def cancel_schedule(self):
        self._paused_session = None
        self.schedules = []
        self.watch_queue.clear()
        self.watch_queue.enabled = False
        self.update_schedule_label()
        self.log('已取消全部排程與監看掃描')

    def run_remaining_schedule_now(self):
        """提早收工、手動觸發，或 BMS2 登入逾時暫停後重新登入續跑剩餘排程。"""
        if self.busy:
            QMessageBox.information(self, '立即掃描剩餘排程', '程式目前正在執行其他工作，請稍候再試。')
            return
        paused = getattr(self, '_paused_session', None)
        if paused:
            self._paused_session = None
            kind = paused.get('kind')
            remaining = paused.get('remaining') or []
            self.update_schedule_label()
            if kind == 'batch_entries' and remaining:
                self.run_batch_entries(remaining, unattended=False)
                return
            if kind == 'batch_names' and remaining:
                self.run_batch(remaining, unattended=True)
                return
            if kind == 'watch':
                self.watch_queue.enabled = True
                if not self.schedule_timer.isActive():
                    self.schedule_timer.start(30 * 1000)
                self.run_watch_pass(force_immediate=False)
                self.update_schedule_label()
                return
        if self.schedules:
            names = list(dict.fromkeys(name for job in self.schedules for name in job['names']))
            self.schedules = []
            self.update_schedule_label()
            self.run_batch(names, unattended=True)
        if self.watch_queue.pending_items():
            self.run_watch_pass(force_immediate=True)
        self.update_schedule_label()

    def run_watch_pass(self, force_immediate=False):
        """執行一輪監看掃描：輕量探測本期是否上傳與筆數穩定，達標即自動掃描並可同步總表。"""
        pending = self.watch_queue.pending_items()
        if not pending or self.busy:
            return {}
        now = datetime.now()
        self.watch_queue.last_check = now
        results = {}
        self.stop_requested = False
        year = self.this_year()
        for item in pending:
            if self.stop_requested:
                break
            label = item.name or item.inventory_id
            self.statusBar().showMessage(f'監看掃描檢查：{label}')
            self.set_busy(True)
            try:
                bridge = self.find_bridge(item.name or item.inventory_id, unattended=True,
                                          inventory_id=item.inventory_id, township=item.sheet)
                history = parse_history(self.fetcher.get(history_url(bridge.inventory_id))) or bridge.records
                latest = history[0] if history else None
                has_current = bool(latest and latest.date.startswith(year) and latest.edit_url)
                html, fp, deru_rows, defect_count = '', '', None, 0
                if has_current:
                    html = self.fetcher.get(latest.edit_url)
                    page = parse_inspection(html)
                    fp, deru_rows, defect_count = page_fingerprint(page)
                should_scan = self.watch_queue.evaluate_probe(
                    item, has_current, defect_count=defect_count, now=datetime.now(),
                    force_immediate=force_immediate, fingerprint=fp, deru_rows=deru_rows)
            except SessionExpiredError:
                self.pause_for_session_expired('watch', context='監看自動輪詢')
                break
            except BridgeChoice as error:
                self.watch_queue.mark_ambiguous(item, str(error))
                self.log(f'監看掃描需人工確認：{label}：{error}')
                continue
            except FetchError as error:
                will_retry = self.watch_queue.mark_timeout(item, str(error))
                self.log(f'監看掃描{"逾時（下輪自動重試）" if will_retry else "連續逾時已暫停"}：{label}：{error}')
                continue
            except (PermissionError, ValueError) as error:
                self.watch_queue.mark_failed(item, str(error))
                self.log(f'監看掃描失敗：{label}：{error}')
                continue
            finally:
                self.set_busy(False)

            if not should_scan:
                self.log(f'監看掃描：{item.display}')
                self.update_schedule_label()
                continue

            self.agency, self.place = bridge.agency or '', bridge.place or ''
            prev_sheet = self.list_sheet
            self.list_sheet = item.sheet or self.sheet_of(bridge)
            self._sheet_book = None
            try:
                ok = self.run_pipeline(html, show=False)
            except SessionExpiredError:
                self.pause_for_session_expired('watch', context='監看自動輪詢')
                break
            finally:
                self.list_sheet = prev_sheet
            if ok:
                self.watch_queue.mark_done(item, now=datetime.now(), fingerprint=fp)
                results[bridge.name] = '已掃描'
                self.log(f'監看掃描完成：{bridge.name}（ID {bridge.inventory_id}）')
            elif self.stop_requested:
                results[bridge.name] = '已停止'
            else:
                will_retry = self.watch_queue.mark_timeout(item, '掃描中斷或逾時（見紀錄）')
                results[bridge.name] = '逾時待自動重試' if will_retry else '失敗（見紀錄）'
            self.update_schedule_label()

        self.update_schedule_label()
        return results

    def check_watch_drift(self):
        """掃後二次覆核：針對已掃完的監看橋梁輕量比對最新主頁指紋，若網站端又有新上傳則標記 STATUS_DRIFT。"""
        done_items = [i for i in self.watch_queue.items if i.status == STATUS_DONE and i.scanned_fingerprint]
        if not done_items or self.busy:
            return []
        changed = []
        year = self.this_year()
        for item in done_items:
            label = item.name or item.inventory_id
            self.statusBar().showMessage(f'檢查網站新上傳：{label}')
            self.set_busy(True)
            try:
                bridge = self.find_bridge(label, unattended=True, inventory_id=item.inventory_id, township=item.sheet)
                history = parse_history(self.fetcher.get(history_url(bridge.inventory_id))) or bridge.records
                latest = history[0] if history else None
                if latest and latest.date.startswith(year) and latest.edit_url:
                    page = parse_inspection(self.fetcher.get(latest.edit_url))
                    fp, _deru_rows, defect_count = page_fingerprint(page)
                    if self.watch_queue.check_drift(item, fp, defect_count=defect_count):
                        changed.append(item.name or item.inventory_id)
                        self.log(f'監看覆核：{item.display}')
            except (FetchError, PermissionError, ValueError) as error:
                self.log(f'檢查網站新上傳失敗（{label}）：{error}')
            finally:
                self.set_busy(False)
        self.update_schedule_label()
        if changed:
            theme.show_toast(self, f'⚠ 偵測到 {len(changed)} 座橋網站有新上傳，可按「立即掃描剩餘排程」重掃', kind='warn', ms=4000)
        else:
            theme.show_toast(self, '✓ 所有已掃橋梁與網站最新資料一致，無新增上傳', kind='info')
        return changed

    def schedule_tick(self):
        """每 30 秒檢查：單次定時排程、監看時段輪詢，以及等待期間每 30 分鐘保持登入。"""
        has_timed = bool(self.schedules)
        has_watch = self.watch_queue.enabled and bool(self.watch_queue.pending_items())
        if not has_timed and not has_watch:
            return
        now = QDateTime.currentDateTime()
        due = [job for job in self.schedules if job['at'] <= now]
        if due:
            if self.busy:
                return                                   # 正在處理別的事：等下一次檢查
            self.schedules = [job for job in self.schedules if job['at'] > now]
            self.update_schedule_label()
            names = list(dict.fromkeys(name for job in due for name in job['names']))
            self.run_batch(names, unattended=True)   # 取消掃描後自動同步總表（未核對的資料易誤會）
            return
        if has_watch and self.watch_queue.is_due(datetime.now()) and not self.busy:
            self.run_watch_pass(force_immediate=False)
            return
        if self.schedule_alive and self.last_alive and self.last_alive.secsTo(now) >= KEEP_ALIVE_SECONDS and not self.busy:
            self.keep_alive()

    def keep_alive(self):
        """讀一次網站（定期檢測查詢頁，唯讀）重設網站的閒置計時；發現已被登出就立即暫停排程並提示。"""
        self.last_alive = QDateTime.currentDateTime()
        try:
            self.fetcher.get(SEARCH_URL)
        except SessionExpiredError:
            self.pause_for_session_expired('watch', context='監看自動輪詢')
            return False
        except (FetchError, PermissionError) as error:
            self.log(f'保持登入：讀取網站失敗：{error}')
            return False
        if '/public/public/login' in self.fetcher.page.url().toString():
            self.pause_for_session_expired('watch', context='監看自動輪詢')
            return False
        self.log('保持登入：已讀取網站')
        return True

    def prescan_priors(self, names):
        """排程加入橋梁後先掃描前期建檔（不等排程時間）：時間到只需掃描本期；沒有本期紀錄則只存前期。
        回傳 {橋名: 結果}。"""
        if self.busy:
            self.log('排程：程式正在處理其他工作，前期改在排程時間一併掃描')
            return {}
        results = {}
        self.stop_requested = False
        for name in names:
            if self.stop_requested:
                break
            self.statusBar().showMessage(f'排程：先掃描前期 {name}')
            self.set_busy(True)
            try:
                bridge = self.find_bridge(name, unattended=True)
                results[name] = self.prescan_prior(bridge)
            except (FetchError, PermissionError, ValueError) as error:
                results[name] = f'失敗：{error}'
            except Stopped as error:
                results[name] = str(error)
            finally:
                self.set_busy(False)
            self.log(f'排程前期建檔：{name}：{results[name]}')
        self.statusBar().showMessage('排程：前期建檔完成，等待排程時間', 8000)
        return results

    def prescan_prior(self, bridge):
        """一座橋的前期：最新一期是本年度 → 前一期；不是 → 最新一期（本期尚未建立）。已建檔過不重掃。"""
        history = parse_history(self.fetcher.get(history_url(bridge.inventory_id))) or bridge.records
        if not history:
            raise ValueError('查無歷史定期檢測紀錄')
        latest = history[0]
        if latest.date.startswith(self.this_year()):
            record = previous_inspection(history, latest.inspect_id, latest.date)
            if record is None:
                return '第一次檢測（沒有前期），本期掃描時依 Excel 規則修正'
        else:
            record = latest
        return self.cached_scan(record, bridge.name)[1]
