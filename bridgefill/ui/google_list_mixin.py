"""⑥ 橋梁總表的 Google 試算表：多組連線設定、匯出 xlsx、本機 Excel 比對導入 Google Mixin。"""
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core import bridge_list
from ..core.google_sync import GoogleSheetClient, GoogleSyncError, read_profiles, script_version_warning, write_profiles
from ..core.local_files import APP_DIR, EXPORTED_LISTS_DIR, KEYS_DIR, USER_DATA_DIR
from . import theme
from .progress_ui import run_with_progress
from .ui_constants import roc_year_of


class GoogleListMixin:
    def list_is_google(self):
        return self.layout_ratios().get('list_mode') == 'google'

    def list_book_name(self):
        """目前同步的總表名稱（存放資料夾的「總表」層）：Google 用連線名稱（預設為試算表名稱），本機用 Excel 檔名；沒設定回傳空白。"""
        try:
            if self.list_is_google():
                return self.google_active() if self.google_client() is not None else ''
            path = self.list_path()
            return path.stem if path else ''
        except Exception:                                   # 設定讀不到不影響存檔，只是不分總表
            return ''

    def google_profiles(self):
        """已存的 Google 試算表連線 {名稱: {url, token}}（可存多個，依試算表名稱命名）。
        舊版只存一組（google_url／google_token）：當作第一個連線。"""
        saved = self.layout_ratios()
        profiles = {k: dict(v) for k, v in (saved.get('google_profiles') or {}).items() if isinstance(v, dict)}
        if not profiles and (saved.get('google_url') or '').strip():
            profiles['Google 試算表'] = {'url': saved['google_url'].strip(), 'token': (saved.get('google_token') or '').strip()}
        return profiles

    def google_active(self):
        """目前使用的連線名稱（沒有或已刪除時用第一個）。"""
        profiles = self.google_profiles()
        name = self.layout_ratios().get('google_active', '')
        return name if name in profiles else next(iter(profiles), '')

    def use_google_profile(self, name):
        if name and name in self.google_profiles():
            self.remember_setting('google_active', name)
            profile = self.google_profiles()[name]
            self.remember_setting('google_url', profile.get('url', ''))      # 相容：舊版欄位同步為目前連線
            self.remember_setting('google_token', profile.get('token', ''))
            self.log(f'Google 試算表：改用「{name}」')
            self.refresh_list_status()

    def google_client(self):
        profile = self.google_profiles().get(self.google_active()) or {}
        url, token = (profile.get('url') or '').strip(), (profile.get('token') or '').strip()
        return GoogleSheetClient(url, token) if url else None

    def google_settings_dialog(self):
        profiles = self.google_profiles()
        active = self.google_active()
        dialog = QDialog(self)
        dialog.setWindowTitle('Google 試算表雲端連線設定（Apps Script）')
        name_box = QComboBox()
        name_box.setEditable(True)
        name_box.addItems(list(profiles))
        name_box.setCurrentText(active)
        name_box.lineEdit().setPlaceholderText('連線名稱（測試連線後自動帶入試算表名稱，可修改）')
        new_btn, delete_btn = QPushButton('新增'), QPushButton('刪除')
        url_box = QLineEdit((profiles.get(active) or {}).get('url', ''))
        url_box.setPlaceholderText('https://script.google.com/macros/s/.../exec')
        token_box = QLineEdit((profiles.get(active) or {}).get('token', ''))
        token_box.setEchoMode(QLineEdit.EchoMode.Password)
        token_box.setPlaceholderText('在 Code.gs 設定的 SECRET_TOKEN 金鑰')
        sheet_url_box = QLineEdit((profiles.get(active) or {}).get('sheet_url', ''))
        sheet_url_box.setPlaceholderText('選填：Google 試算表檢視網址（測試連線會自動帶入，供「開啟總表」檢核用）')
        status = QLabel('請先在 Google 試算表「擴充功能 → Apps Script」貼上 templates\\scripts\\Code.gs 並部署為網頁應用程式。\n'
                        '修改：選連線名稱後直接改網址或金鑰，按「儲存」；亦可將連線設定 .json 直接放入 user_data\\keys\\，開啟程式即自動讀取匹配。')
        status.setWordWrap(True)
        missing_vault = set(self.missing_vault_tokens()) if hasattr(self, 'missing_vault_tokens') else set()
        if active and f'Google 試算表「{active}」' in missing_vault and not token_box.text().strip():
            status.setText(f'⚠ 「{active}」的金鑰儲存於原電腦的 Windows 認證管理員，本機尚未建立。\n'
                           '若此程式資料夾是從其他電腦複製而來，請按「匯入…」載入團隊連線設定檔，或重新貼上金鑰後按「儲存」。')
            status.setStyleSheet('color:#b45309;')
        test_btn = QPushButton('測試連線')

        def run_test():
            client = GoogleSheetClient(url_box.text(), token_box.text())
            try:
                res = run_with_progress(
                    dialog, '測試 Google 試算表連線', '正在連線 Google Apps Script 驗證網址與金鑰…',
                    client.ping, detail='請稍候，連線成功後將自動帶入試算表名稱',
                )
                sheets = '、'.join(res.get('sheets') or [])
                warn = script_version_warning(res, 'Code.gs')
                status.setText(f"✅ 連線成功：{res.get('title', '')}（工作表：{sheets or '無'}）" + (f'\n⚠ {warn}' if warn else ''))
                status.setStyleSheet('color:#b45309;' if warn else 'color:#2e7d32;')
                title = str(res.get('title') or '').strip()
                if title and (not name_box.currentText().strip() or name_box.currentText() not in profiles):
                    name_box.setCurrentText(title)              # 依試算表（Excel）名稱命名
                if res.get('sheet_url'):
                    sheet_url_box.setText(str(res['sheet_url']).strip())
            except GoogleSyncError as error:
                status.setText(f'⚠ 連線失敗：{error}')
                status.setStyleSheet('color:#c00000;')

        test_btn.clicked.connect(run_test)

        def show(name):
            profile = profiles.get(name) or {}
            if name in profiles:
                url_box.setText(profile.get('url', ''))
                token_box.setText(profile.get('token', ''))
                sheet_url_box.setText(profile.get('sheet_url', ''))

        def add_new():
            name_box.setCurrentText('')
            url_box.clear()
            token_box.clear()
            sheet_url_box.clear()
            status.setText('貼上另一個試算表的 Apps Script 網址與金鑰，按「測試連線」會自動帶入試算表名稱與試算表網址。')
            status.setStyleSheet('')

        def delete():
            name = name_box.currentText().strip()
            if name in profiles and QMessageBox.question(dialog, '刪除連線', f'刪除「{name}」這組連線設定？（不會動到 Google 試算表本身）') \
                    == QMessageBox.StandardButton.Yes:
                profiles.pop(name)
                name_box.removeItem(name_box.findText(name))
                show(name_box.currentText())
        def export_profiles():
            """匯出連線設定（網址＋金鑰＋試算表檢視網址）給團隊：預設全部，可只匯出目前這一組。"""
            current = name_box.currentText().strip()
            if current and url_box.text().strip():
                entry = {'url': url_box.text().strip(), 'token': token_box.text().strip()}
                if sheet_url_box.text().strip():
                    entry['sheet_url'] = sheet_url_box.text().strip()
                elif (profiles.get(current) or {}).get('sheet_url'):
                    entry['sheet_url'] = profiles[current]['sheet_url']
                profiles[current] = entry
            if not profiles:
                QMessageBox.information(dialog, '匯出連線設定', '還沒有任何連線設定。')
                return
            box = QMessageBox(dialog)
            box.setWindowTitle('匯出連線設定')
            box.setText(f'要匯出哪些連線？\n（檔案含網址與金鑰，請只傳給團隊成員，不要公開分享）')
            every = box.addButton(f'全部（{len(profiles)} 組）', QMessageBox.ButtonRole.AcceptRole)
            one = box.addButton(f'只有「{current}」', QMessageBox.ButtonRole.AcceptRole) if current in profiles else None
            box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() not in (every, one):
                return
            chosen = profiles if box.clickedButton() is every else {current: profiles[current]}
            keys_folder = Path(getattr(self, 'keys_dir', None) or KEYS_DIR)
            keys_folder.mkdir(parents=True, exist_ok=True)
            target, _ = QFileDialog.getSaveFileName(dialog, '匯出 Google 試算表連線設定',
                                                    str(keys_folder / 'Google試算表連線設定.json'), '連線設定 (*.json)')
            if not target:
                return
            write_profiles(target, chosen)
            status.setText(f'已匯出 {len(chosen)} 組連線：{target}')
            status.setStyleSheet('color:#2e7d32;')

        def import_profiles():
            """匯入團隊給的連線設定檔：同名的連線以檔案內容更新（換網址或金鑰時用），其餘新增。"""
            keys_folder = Path(getattr(self, 'keys_dir', None) or KEYS_DIR)
            start_dir = keys_folder if keys_folder.is_dir() and any(keys_folder.glob('*.json')) else APP_DIR
            source, _ = QFileDialog.getOpenFileName(dialog, '匯入 Google 試算表連線設定', str(start_dir), '連線設定 (*.json)')
            if not source:
                return
            try:
                items = read_profiles(source)
            except GoogleSyncError as error:
                QMessageBox.warning(dialog, '匯入連線設定', str(error))
                return
            updated = [k for k in items if k in profiles and profiles[k] != items[k]]
            added = [k for k in items if k not in profiles]
            profiles.update(items)
            for name in added:
                name_box.addItem(name)
            name_box.setCurrentText(next(iter(items)))
            show(name_box.currentText())
            status.setText(f'已匯入：新增 {len(added)} 組、更新 {len(updated)} 組（按「儲存」後生效）'
                           + (f'；更新：{"、".join(updated)}' if updated else ''))
            status.setStyleSheet('color:#2e7d32;')
        export_btn, import_btn = QPushButton('匯出…'), QPushButton('匯入…')
        keys_btn = QPushButton('金鑰資料夾')
        export_btn.setToolTip('把連線設定（網址與金鑰）存成 JSON 檔（預設存至 user_data\\keys\\），給團隊成員匯入或自動讀取')
        import_btn.setToolTip('匯入團隊給的連線設定檔；同名的連線會更新網址與金鑰（換金鑰時用）')
        keys_btn.setToolTip('開啟 user_data\\keys\\：將 Google 總表或規則表連線 .json 放進此資料夾，開啟程式就會自動讀取匹配')
        export_btn.clicked.connect(export_profiles)
        import_btn.clicked.connect(import_profiles)
        keys_btn.clicked.connect(self.open_keys_folder)
        name_box.currentTextChanged.connect(show)
        new_btn.clicked.connect(add_new)
        delete_btn.clicked.connect(delete)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('儲存')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form = QGridLayout()
        form.addWidget(QLabel('連線名稱'), 0, 0)
        form.addWidget(name_box, 0, 1)
        names_row = QHBoxLayout()
        names_row.addWidget(new_btn)
        names_row.addWidget(delete_btn)
        names_row.addWidget(export_btn)
        names_row.addWidget(import_btn)
        names_row.addWidget(keys_btn)
        form.addLayout(names_row, 0, 2)
        form.addWidget(QLabel('網頁應用程式網址'), 1, 0)
        form.addWidget(url_box, 1, 1)
        form.addWidget(QLabel('連線金鑰 Token'), 2, 0)
        form.addWidget(token_box, 2, 1)
        form.addWidget(test_btn, 2, 2)
        form.addWidget(QLabel('試算表網址（檢核）'), 3, 0)
        form.addWidget(sheet_url_box, 3, 1, 1, 2)
        layout = QVBoxLayout(dialog)
        layout.addLayout(form)
        layout.addWidget(status)
        layout.addWidget(buttons)
        dialog.resize(640, 240)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name = name_box.currentText().strip() or 'Google 試算表'
            if url_box.text().strip():
                entry = {'url': url_box.text().strip(), 'token': token_box.text().strip()}
                if sheet_url_box.text().strip():
                    entry['sheet_url'] = sheet_url_box.text().strip()
                profiles[name] = entry
            self.remember_setting('google_profiles', profiles)
            self.remember_setting('google_active', name if name in profiles else next(iter(profiles), ''))
            self.use_google_profile(self.google_active())
            self.list_mode_google.setChecked(True)
            self.remember_setting('list_mode', 'google')
            self.refresh_list_status()
        else:
            self.remember_setting('google_profiles', self.google_profiles())   # 取消：不變（含舊版轉換）

    def export_cloud_xlsx(self):
        client = self.google_client()
        if client is None:
            QMessageBox.information(self, '從雲端匯出 Excel', '請先按「設定雲端連線…」輸入 Google Apps Script 網址與金鑰。')
            return
        year = roc_year_of(f'{self.this_year()}-01-01')
        base = self.safe_name(self.google_active() or f'{year}年北雲林自檢橋梁總表')
        target, _ = QFileDialog.getSaveFileName(self, '匯出正式排版總表 Excel',
                                                str(EXPORTED_LISTS_DIR / f'{base}-正式排版.xlsx'), 'Excel 檔 (*.xlsx)')
        if not target:
            return
        self.set_busy(True)
        try:
            summary = run_with_progress(
                self, '從雲端匯出正式排版 Excel', '正在從 Google 試算表讀取全部工作表並套用標準版型…',
                client.export_to_xlsx, target, year=year,
                detail=f'目標檔案：{Path(target).name}',
            )
        except GoogleSyncError as error:
            self.log(f'雲端匯出失敗：{error}')
            QMessageBox.warning(self, '從雲端匯出 Excel', str(error))
            return
        finally:
            self.set_busy(False)
        self.log('雲端匯出正式排版 Excel：' + '；'.join(summary))
        QMessageBox.information(self, '從雲端匯出 Excel', f'已匯出正式排版總表：\n{target}\n\n' + '\n'.join(summary))

    def import_excel_to_google_dialog(self):
        """其他功能 → 年度總表初始化與前期建檔 → 本機 Excel 比對導入 Google 試算表（v4.10）：
        將原本寫在本機 Excel 總表的已完成檢測橋梁資料，與雲端 Google 試算表逐橋逐欄比對差異，預覽確認後批次寫入雲端。"""
        from ..core.google_sync import compare_excel_with_cloud

        profiles = self.google_profiles()
        if not profiles:
            QMessageBox.information(
                self, '本機 Excel 導入 Google 試算表',
                '尚未設定 Google 試算表連線，請先到「⑥ 橋梁總表」切換 Google 試算表並設定 Apps Script 網址與金鑰。',
            )
            return

        dlg = QDialog(self)
        dlg.setWindowTitle('本機 Excel 比對導入 Google 試算表（已完成檢測橋梁同步）')
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        # ── 頂部來源與目標設定卡 ──
        top_card = QFrame()
        top_card.setObjectName('BasicBar')
        tc = QGridLayout(top_card)
        tc.setContentsMargins(12, 9, 12, 9)
        tc.setHorizontalSpacing(8)
        tc.setVerticalSpacing(6)

        init_xlsx = str(self.list_path() or '')
        excel_edit = QLineEdit(init_xlsx)
        excel_edit.setPlaceholderText('選擇原本填寫的本機橋梁總表 Excel（.xlsx）…')
        btn_pick_xl = QPushButton('選擇 Excel…')

        profile_combo = QComboBox()
        profile_combo.addItems(list(profiles.keys()))
        if self.google_active() in profiles:
            profile_combo.setCurrentText(self.google_active())
        btn_compare = QPushButton('🔍 開始比對差異')
        theme.primary(btn_compare)

        tc.addWidget(QLabel('本機 Excel 總表'), 0, 0)
        tc.addWidget(excel_edit, 0, 1)
        tc.addWidget(btn_pick_xl, 0, 2)
        tc.addWidget(QLabel('目標 Google 試算表'), 1, 0)
        tc.addWidget(profile_combo, 1, 1)
        tc.addWidget(btn_compare, 1, 2)
        tc.setColumnStretch(1, 1)
        outer.addWidget(top_card)

        # ── 篩選與寫入策略列 ──
        filter_row = theme.FlowLayout(hspacing=10, vspacing=4)
        sheet_combo = QComboBox()
        sheet_combo.addItem('全部工作表')
        sheet_combo.setMinimumWidth(110)
        only_done_cb = QCheckBox('僅顯示已完成／有本期資料的橋')
        only_done_cb.setChecked(True)
        only_diff_cb = QCheckBox('只顯示有差異的橋')
        only_diff_cb.setChecked(True)
        rb_overwrite = QRadioButton('以 Excel 覆蓋有差異欄位（推薦導入已完成橋梁）')
        rb_blank = QRadioButton('僅補齊 Google 試算表空白格')
        rb_overwrite.setChecked(True)
        mode_grp = QButtonGroup(dlg)
        mode_grp.addButton(rb_overwrite, 0)
        mode_grp.addButton(rb_blank, 1)

        s_wrap = QWidget()
        sl = QHBoxLayout(s_wrap)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(6)
        sl.addWidget(QLabel('工作表'))
        sl.addWidget(sheet_combo)
        filter_row.addWidget(s_wrap)
        filter_row.addWidget(only_done_cb)
        filter_row.addWidget(only_diff_cb)
        filter_row.addWidget(rb_overwrite)
        filter_row.addWidget(rb_blank)
        outer.addLayout(filter_row)

        # ── 主比對清單表格 ──
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(('導入', '工作表', '橋梁名稱', '二代系統 ID', 'Excel 狀態', '比對差異摘要'))
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(28)
        hh = table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 44)
        table.setColumnWidth(1, 84)
        table.setColumnWidth(3, 98)
        table.setColumnWidth(4, 106)
        outer.addWidget(table, 3)

        # ── 下方欄位差異明細預覽 ──
        detail_lbl = QLabel('<b>差異明細預覽</b>（點選上方任一座橋查看逐欄原值 ➜ 導入值；公式欄與空白格一律安全跳過）')
        detail_lbl.setStyleSheet('color:#334155; font-size:9pt;')
        outer.addWidget(detail_lbl)

        detail_tbl = QTableWidget(0, 3)
        detail_tbl.setHorizontalHeaderLabels(('欄位名稱', 'Google 試算表現值', '➜ 本機 Excel 導入值'))
        detail_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        detail_tbl.setAlternatingRowColors(True)
        detail_tbl.verticalHeader().setVisible(False)
        detail_tbl.verticalHeader().setDefaultSectionSize(26)
        dh = detail_tbl.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        detail_tbl.setMaximumHeight(155)
        outer.addWidget(detail_tbl, 2)

        # ── 進度條與狀態 ──
        progress = QProgressBar()
        progress.hide()
        status_lbl = QLabel('請選擇本機 Excel 總表後按「🔍 開始比對差異」。')
        status_lbl.setWordWrap(True)
        status_lbl.setStyleSheet('color:#475569;')
        outer.addWidget(progress)
        outer.addWidget(status_lbl)

        # ── 底部單一整合操作列 ──
        btn_sel_all = QPushButton('全選可導入')
        btn_sel_none = QPushButton('取消全選')
        count_lbl = QLabel('')
        count_lbl.setStyleSheet('color:#00549e; font-weight:bold;')
        btn_close = QPushButton('關閉')
        btn_write = QPushButton('✓ 寫入勾選的橋至 Google 試算表')
        btn_write.setEnabled(False)
        theme.send(btn_write)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(btn_sel_all)
        footer.addWidget(btn_sel_none)
        footer.addWidget(count_lbl, 1)
        footer.addWidget(btn_close)
        footer.addWidget(btn_write)
        outer.addLayout(footer)

        state = {'cloud_data': None, 'all_diffs': [], 'visible': [], 'checked': set(), 'running': False}
        bold_font = QFont()
        bold_font.setBold(True)

        def item_key(d):
            return (d.sheet, d.row, d.inventory_id, d.name)

        def active_client():
            pname = profile_combo.currentText()
            p = profiles.get(pname) or {}
            url = str(p.get('url') or '').strip()
            return GoogleSheetClient(url, str(p.get('token') or '').strip()) if url else None

        def update_counts():
            chosen = [d for d in state['all_diffs'] if item_key(d) in state['checked'] and d.matched_cloud and d.diffs]
            cells = sum(len(d.diffs) for d in chosen)
            count_lbl.setText(f'已勾選 {len(chosen)} 座（共 {cells} 格將寫入）' if state['all_diffs'] else '')
            btn_write.setEnabled(bool(chosen) and not state['running'])

        def show_details(row_idx):
            detail_tbl.setRowCount(0)
            if not 0 <= row_idx < len(state['visible']):
                return
            d = state['visible'][row_idx]
            detail_lbl.setText(f'<b>差異明細預覽</b>：{d.sheet} — {d.name}（ID {d.inventory_id or "—"}，共 {len(d.diffs)} 欄差異）')
            detail_tbl.setRowCount(len(d.diffs))
            for r, (_k, label, cl_v, ex_v) in enumerate(d.diffs):
                c0 = QTableWidgetItem(label)
                c0.setFont(bold_font)
                c1 = QTableWidgetItem(cl_v or '（空白）')
                c1.setForeground(QColor('#64748b'))
                c2 = QTableWidgetItem(ex_v)
                c2.setFont(bold_font)
                c2.setForeground(QColor('#00549e'))
                detail_tbl.setItem(r, 0, c0)
                detail_tbl.setItem(r, 1, c1)
                detail_tbl.setItem(r, 2, c2)

        def rebuild_table():
            table.blockSignals(True)
            table.setRowCount(0)
            state['visible'] = []
            sel_s = sheet_combo.currentText()
            want_done = only_done_cb.isChecked()
            want_diff = only_diff_cb.isChecked()
            for d in state['all_diffs']:
                if sel_s != '全部工作表' and d.sheet != sel_s:
                    continue
                if want_done and not d.has_current_data:
                    continue
                if want_diff and d.matched_cloud and not d.diffs:
                    continue
                state['visible'].append(d)
            table.setRowCount(len(state['visible']))
            for r, d in enumerate(state['visible']):
                can_import = d.matched_cloud and bool(d.diffs)
                chk = QTableWidgetItem('')
                chk.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if can_import:
                    chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                    chk.setCheckState(Qt.CheckState.Checked if item_key(d) in state['checked'] else Qt.CheckState.Unchecked)
                else:
                    chk.setFlags(Qt.ItemFlag.ItemIsSelectable)
                c1 = QTableWidgetItem(d.sheet)
                c1.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                c2 = QTableWidgetItem(d.name)
                c2.setFont(bold_font)
                c3 = QTableWidgetItem(d.inventory_id or '—')
                c3.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                c4 = QTableWidgetItem(d.status_tag)
                c4.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                c4.setForeground(QColor('#1b5e20') if d.completed else (QColor('#00549e') if d.has_current_data else QColor('#64748b')))
                if not d.matched_cloud:
                    summary_txt = '⚠ 雲端試算表查無此橋（未導入）'
                    c5 = QTableWidgetItem(summary_txt)
                    c5.setForeground(QColor('#b45309'))
                elif not d.diffs:
                    c5 = QTableWidgetItem('✓ 兩邊資料已完全一致')
                    c5.setForeground(QColor('#64748b'))
                else:
                    names = [lbl.split('(')[0] for _, lbl, _, _ in d.diffs]
                    preview = '、'.join(names[:4]) + ('…' if len(names) > 4 else '')
                    c5 = QTableWidgetItem(f'將更新 {len(d.diffs)} 欄：{preview}')
                    c5.setForeground(QColor('#00549e'))
                table.setItem(r, 0, chk)
                table.setItem(r, 1, c1)
                table.setItem(r, 2, c2)
                table.setItem(r, 3, c3)
                table.setItem(r, 4, c4)
                table.setItem(r, 5, c5)
            table.blockSignals(False)
            if state['visible']:
                table.selectRow(0)
                show_details(0)
            else:
                detail_tbl.setRowCount(0)
            update_counts()

        def recompute_diffs():
            xl = Path(excel_edit.text().strip())
            if not xl.is_file() or state['cloud_data'] is None:
                return
            try:
                diffs = compare_excel_with_cloud(xl, state['cloud_data'], fill_blank_only=rb_blank.isChecked())
            except bridge_list.ListError as error:
                QMessageBox.warning(dlg, '讀取 Excel 失敗', str(error))
                return
            state['all_diffs'] = diffs
            # 預設自動勾選「已完成／有本期資料且雲端有對應差異」的橋
            state['checked'] = {
                item_key(d) for d in diffs if d.matched_cloud and d.diffs and d.has_current_data
            }
            sheets = list(dict.fromkeys(d.sheet for d in diffs))
            cur_s = sheet_combo.currentText()
            sheet_combo.blockSignals(True)
            sheet_combo.clear()
            sheet_combo.addItem('全部工作表')
            sheet_combo.addItems(sheets)
            if cur_s in sheets:
                sheet_combo.setCurrentText(cur_s)
            sheet_combo.blockSignals(False)
            rebuild_table()
            n_diff = sum(1 for d in diffs if d.matched_cloud and d.diffs)
            n_done = sum(1 for d in diffs if d.matched_cloud and d.diffs and d.has_current_data)
            n_miss = sum(1 for d in diffs if not d.matched_cloud)
            status_lbl.setText(
                f'比對完成：Excel 共 {len(diffs)} 座橋；其中 {n_diff} 座與雲端有差異（已完成／有本期資料 {n_done} 座已預設勾選）'
                + (f'；{n_miss} 座雲端查無對應列。' if n_miss else '。')
            )
            status_lbl.setStyleSheet('color:#00549e; font-weight:bold;')

        def run_compare():
            xl = Path(excel_edit.text().strip())
            if not xl.is_file():
                QMessageBox.information(dlg, '選擇 Excel', '請先選擇有效的本機 Excel 橋梁總表檔（.xlsx）。')
                return
            client = active_client()
            if client is None:
                QMessageBox.information(dlg, 'Google 試算表', '選定的 Google 試算表連線無效。')
                return
            status_lbl.setText('正在從 Google 試算表讀取雲端最新資料並逐格比對，請稍候…')
            status_lbl.setStyleSheet('color:#475569;')
            QApplication.processEvents()
            try:
                state['cloud_data'] = client.export_all()
            except GoogleSyncError as error:
                status_lbl.setText(f'讀取 Google 試算表失敗：{error}')
                status_lbl.setStyleSheet('color:#b91c1c;')
                QMessageBox.warning(dlg, '讀取雲端失敗', str(error))
                return
            recompute_diffs()

        def pick_excel():
            start = str(Path(excel_edit.text()).parent if excel_edit.text().strip() else APP_DIR)
            chosen, _ = QFileDialog.getOpenFileName(dlg, '選擇本機橋梁總表 Excel', start, 'Excel 檔 (*.xlsx)')
            if chosen:
                excel_edit.setText(chosen)

        def on_item_changed(item):
            if item.column() != 0:
                return
            r = item.row()
            if 0 <= r < len(state['visible']):
                d = state['visible'][r]
                if item.checkState() == Qt.CheckState.Checked:
                    state['checked'].add(item_key(d))
                else:
                    state['checked'].discard(item_key(d))
                update_counts()

        def select_visible(on):
            table.blockSignals(True)
            for r, d in enumerate(state['visible']):
                if not (d.matched_cloud and d.diffs):
                    continue
                chk = table.item(r, 0)
                if chk is not None:
                    chk.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                if on:
                    state['checked'].add(item_key(d))
                else:
                    state['checked'].discard(item_key(d))
            table.blockSignals(False)
            update_counts()

        def run_write():
            chosen = [d for d in state['all_diffs'] if item_key(d) in state['checked'] and d.matched_cloud and d.diffs]
            if not chosen:
                return
            client = active_client()
            if client is None:
                return
            total_cells = sum(len(d.diffs) for d in chosen)
            ans = QMessageBox.question(
                dlg, '確認寫入 Google 試算表',
                f'確定將勾選的 {len(chosen)} 座橋（共 {total_cells} 個差異欄位）寫入 Google 試算表「{profile_combo.currentText()}」？\n\n'
                '（身分識別欄、公式欄與 Excel 空白格均已自動排除；已填「系統填寫完成」或下橋路徑的橋名於 Google 試算表將顯示黃底）',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            state['running'] = True
            btn_write.setEnabled(False)
            btn_compare.setEnabled(False)
            progress.setRange(0, len(chosen))
            progress.setValue(0)
            progress.show()
            ok_cnt, fail_msgs = 0, []
            for idx, d in enumerate(chosen, 1):
                status_lbl.setText(f'正在寫入 ({idx}/{len(chosen)})：{d.sheet} — {d.name}（{len(d.diffs)} 欄）…')
                QApplication.processEvents()
                try:
                    client.import_excel_bridge(d)
                    ok_cnt += 1
                    self.log(f'Excel 導入 Google 試算表：{d.sheet} {d.name}（更新 {len(d.diffs)} 欄）')
                except GoogleSyncError as error:
                    fail_msgs.append(f'{d.sheet} {d.name}：{error}')
                    self.log(f'Excel 導入 Google 試算表失敗（{d.name}）：{error}')
                progress.setValue(idx)
                QApplication.processEvents()
            state['running'] = False
            btn_compare.setEnabled(True)
            summary = f'✓ 導入完成：成功寫入 {ok_cnt}／{len(chosen)} 座橋至 Google 試算表「{profile_combo.currentText()}」'
            if fail_msgs:
                summary += f'（失敗 {len(fail_msgs)} 座）'
            status_lbl.setText(summary)
            status_lbl.setStyleSheet('color:#1b5e20; font-weight:bold;' if not fail_msgs else 'color:#b45309; font-weight:bold;')
            theme.show_toast(self, summary, kind='success' if not fail_msgs else 'warn', ms=4000)
            if fail_msgs:
                QMessageBox.warning(dlg, '部分橋梁導入失敗', summary + '\n\n' + '\n'.join(fail_msgs[:15]))
            else:
                QMessageBox.information(dlg, '導入完成', summary + '\n\n將自動重新比對確認兩邊已同步。')
                run_compare()

        btn_pick_xl.clicked.connect(pick_excel)
        btn_compare.clicked.connect(run_compare)
        sheet_combo.currentIndexChanged.connect(lambda *_: rebuild_table())
        only_done_cb.toggled.connect(lambda *_: rebuild_table())
        only_diff_cb.toggled.connect(lambda *_: rebuild_table())
        rb_overwrite.toggled.connect(lambda *_: recompute_diffs() if state['cloud_data'] is not None else None)
        table.itemChanged.connect(on_item_changed)
        table.currentCellChanged.connect(lambda r, *_: show_details(r))
        btn_sel_all.clicked.connect(lambda: select_visible(True))
        btn_sel_none.clicked.connect(lambda: select_visible(False))
        btn_close.clicked.connect(dlg.reject)
        btn_write.clicked.connect(run_write)

        dlg.resize(900, 660)
        dlg.exec()
