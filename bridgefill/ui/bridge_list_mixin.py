"""⑥ 橋梁總表（本機 Excel 與 Google 試算表同步、前期建檔、跳過流程）Mixin。"""
import json
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QRadioButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from ..core import bridge_list, list_template, progress_tracker
from ..core.bridge_photos import parse_photo_list, photo_list_url, six_uploaded
from ..core.fill import DONE, FAILED, PENDING as FILL_PENDING, READY, REVIEW
from ..core.google_sync import GoogleSyncError, script_version_warning
from ..core.local_files import APP_DIR, BACKUP_DIR, EXPORTED_LISTS_DIR, SCHEDULE_DIR, SHEETS_DIR
from ..core.matching import KIND_REPAIRED, audit_current_defects, defects_from_scan
from ..core.opinion import entries_from
from ..core.scheduler import load_list_bridges
from ..core.storage import atomic_write_json
from ..site.pages import parse_basic_data, parse_history, parse_repairs
from ..site.scan import Stopped, basic_urls, deck_thickness, history_url, repair_url
from . import theme
from .progress_dashboard import ProgressDashboardWidget
from .progress_ui import BusyProgressDialog, InlineProgressBanner, run_with_progress
from .fetcher import SessionExpiredError
from .fetcher import FetchError
from .filler import OPINION_KEY
from .ui_constants import SKIP_TEXT, repaired_note, roc_year_of, run_bg, split_names


class BridgeListMixin:
    def list_path(self):
        path = self.layout_ratios().get('list_path', '')
        return Path(path) if path else None

    def load_list_settings(self):
        self.card.set_auto_current(bool(self.layout_ratios().get('auto_current_photos', False)))   # 上次的照片設定
        self.card.set_photo_sides(tuple(self.layout_ratios().get('photo_sides') or ('current',)))
        self.list_auto.setChecked(self.layout_ratios().get('list_auto', True))
        self.list_auto.toggled.connect(self._on_list_auto_toggled)
        self.refresh_list_status()

    def _on_list_auto_toggled(self, on):
        self.remember_setting('list_auto', bool(on))
        self._update_manual_sync_button()

    def _update_manual_sync_button(self):
        """⑤「輸出到總表」條件按鈕：勾選「同步輸出到總表」時停用，未勾選且有總表目標與開啟橋梁時可用。"""
        btn = self.buttons.get('list_sync')
        if btn is None:
            return
        auto_on = bool(getattr(self, 'list_auto', None) and self.list_auto.isChecked())
        is_cloud = self.list_is_google()
        ready = (self.google_client() is not None) if is_cloud else bool(self.list_path() and self.list_path().is_file())
        current = self.current_header.get('橋梁名稱', '') if getattr(self, 'pairs', None) else ''
        btn.setText('輸出到總表')
        if auto_on:
            btn.setEnabled(False)
            btn.setToolTip('已勾選「同步輸出到總表」，輸出 Excel 時將自動寫入總表（取消勾選即可改用手動輸出到總表）')
        else:
            btn.setEnabled(ready and bool(current) and not self.busy)
            target_txt = f'Google 試算表（{self.google_active()}）' if is_cloud else (self.list_path().name if self.list_path() else '尚未設定總表')
            btn.setToolTip(
                f'將「{current}」手動寫入目前總表目標：{target_txt}' if current
                else f'尚未開啟橋梁（目前總表目標：{target_txt}）'
            )

    def build_list_tab(self):
        """建置「工作進度溫度計」共用頁（主視窗頂部第 3 段滑軌：寫入總表設定＋雙軌溫度計＋週橋孔預估＋年度建表入口）。"""
        dash = ProgressDashboardWidget(self)
        self.progress_dashboard = dash
        self.list_buttons = {}
        if 'list_sync' in self.buttons:
            self.list_buttons['sync'] = self.buttons['list_sync']
        self.list_label = dash.list_label
        self.list_status = dash.list_status
        self.list_mode_local = dash.list_mode_local
        self.list_mode_google = dash.list_mode_google
        self.list_mode_group = dash.list_mode_group
        self.google_pick = dash.google_pick
        self.cloud_stats_banner = dash.cloud_stats_banner
        self.list_source_buttons = {
            'open': dash.btn_open_target,
            'choose': dash.btn_choose_local,
            'cloud_cfg': dash.btn_cloud_cfg,
            'cloud_stats': dash.btn_calc_progress,
            'cloud_export': dash.btn_cloud_export,
            'scan_dates': dash.btn_scan_dates,
        }
        self.list_batch_frame = dash.list_batch_frame
        self.list_batch_title = dash.list_batch_title
        self.list_batch_stop_btn = dash.list_batch_stop_btn
        self.list_batch_bar = dash.list_batch_bar
        self.list_batch_meta = dash.list_batch_meta
        self.list_batch_detail = dash.list_batch_detail
        self.new_list_workflow_btn = dash.new_list_workflow_btn
        self.thermo_table = dash.town_table
        return dash

    def _active_schedule_dir(self) -> Path:
        custom = getattr(self, 'schedule_dir', None)
        path = Path(custom) if custom else SCHEDULE_DIR
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _active_book_name(self) -> str:
        if self.list_is_google():
            return str(self.google_active() or '').strip() or 'Google總表'
        path = self.list_path()
        return path.stem if path else '未命名總表'

    def open_schedule_dir(self):
        """開啟 user_data\\schedule\\ 可遷移掃描進度快取資料夾。"""
        folder = self._active_schedule_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _metrics_to_legacy_stats(self, metrics: progress_tracker.DashboardMetrics, updated_at: str = '') -> dict:
        """將 DashboardMetrics 轉為向下相容之 stats dict（供狀態列文字與既有呼叫端使用）。"""
        return {
            'total': metrics.total,
            'active_total': metrics.active_total,
            'done': metrics.filled_bridges,
            'done_program': metrics.filled_program,
            'done_manual': metrics.filled_manual,
            'inspected': metrics.inspected_bridges,
            'backlog': metrics.backlog_bridges,
            'exempt': metrics.exempt,
            'with_path': metrics.with_path,
            'by_sheet': [
                {
                    'sheet': s['sheet'],
                    'total': s['total'],
                    'active_total': s['active_total'],
                    'done': s['filled'],
                    'done_program': s['filled_program'],
                    'done_manual': s['filled_manual'],
                    'inspected': s['inspected'],
                    'backlog': s['backlog'],
                    'exempt': s['exempt'],
                    'with_path': s['with_path'],
                }
                for s in metrics.by_sheet
            ],
            'at': updated_at,
            '_metrics': metrics,
            '_ts': datetime.now(),
        }

    def render_progress_thermometer(self, stats_or_metrics, *, source_label: str = ''):
        """將 DashboardMetrics（或相容之 stats dict）渲染至「工作進度溫度計」共用介面。"""
        dash = getattr(self, 'progress_dashboard', None)
        if dash is None:
            return
        if isinstance(stats_or_metrics, progress_tracker.DashboardMetrics):
            dash.render_metrics(stats_or_metrics, source_label=source_label)
            return
        if isinstance(stats_or_metrics, dict):
            metrics = stats_or_metrics.get('_metrics')
            ts = str(stats_or_metrics.get('at') or '')
            if isinstance(metrics, progress_tracker.DashboardMetrics):
                dash.render_metrics(metrics, source_label=source_label, updated_at=ts)
                return
            # 向下相容純 stats dict（例：舊單元測試或精簡統計）
            total = int(stats_or_metrics.get('total', 0) or 0)
            if total <= 0:
                dash.render_metrics(None, source_label=source_label)
                return
            ex = int(stats_or_metrics.get('exempt', 0) or 0)
            act = int(stats_or_metrics.get('active_total') if stats_or_metrics.get('active_total') is not None else max(total - ex, 0))
            done = int(stats_or_metrics.get('done', 0) or 0)
            man = int(stats_or_metrics.get('done_manual', 0) or 0)
            prog = int(stats_or_metrics.get('done_program') if stats_or_metrics.get('done_program') is not None else max(done - man, 0))
            insp = int(stats_or_metrics.get('inspected', done) or done)
            wp = int(stats_or_metrics.get('with_path', 0) or 0)
            by_s = []
            for s in stats_or_metrics.get('by_sheet') or []:
                if not isinstance(s, dict):
                    continue
                st = int(s.get('total', 0) or 0)
                sex = int(s.get('exempt', 0) or 0)
                sa = int(s.get('active_total') if s.get('active_total') is not None else max(st - sex, 0))
                sd = int(s.get('done', 0) or 0)
                sm = int(s.get('done_manual', 0) or 0)
                sp = int(s.get('done_program') if s.get('done_program') is not None else max(sd - sm, 0))
                si = int(s.get('inspected', sd) or sd)
                by_s.append({
                    'sheet': str(s.get('sheet') or ''),
                    'total': st, 'active_total': sa, 'exempt': sex,
                    'inspected': si, 'inspected_spans': si,
                    'filled': sd, 'filled_program': sp, 'filled_manual': sm, 'filled_spans': sd,
                    'backlog': max(si - sd, 0), 'total_spans': sa, 'with_path': int(s.get('with_path', 0) or 0),
                })
            compat = progress_tracker.DashboardMetrics(
                total=total, active_total=act, exempt=ex,
                inspected_bridges=insp, filled_bridges=done,
                filled_program=prog, filled_manual=man,
                backlog_bridges=max(insp - done, 0), remaining_bridges=max(act - insp, 0),
                with_path=wp, total_spans=act, inspected_spans=insp, filled_spans=done,
                remaining_spans=max(act - insp, 0), by_sheet=by_s,
            )
            dash.render_metrics(compat, source_label=source_label, updated_at=ts)
            return
        dash.render_metrics(None, source_label=source_label)

    def _compute_local_excel_stats(self, path: Path) -> dict:
        """從本機橋梁總表 Excel＋user_data\\schedule\\ 快取計算完整工作進度溫度計統計。"""
        catalog = load_list_bridges(local_path=path)
        cache = progress_tracker.load_schedule_cache(self._active_schedule_dir(), path.stem)
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        metrics = progress_tracker.compute_dashboard_metrics(catalog.get('bridges') or [], cache, schema=schema)
        return self._metrics_to_legacy_stats(metrics, updated_at=datetime.now().strftime('%H:%M'))

    def open_new_list_workflow_dialog(self):
        """「建立新橋梁總表作業」獨立導引彈窗（步驟一初始化 1→2→3；步驟二建檔 1→2→3＋缺 ID 檢視）。"""
        dlg = QDialog(self)
        dlg.setWindowTitle('建立新橋梁總表作業（年度初始化與前期建檔導引）')
        dlg.resize(760, 560)
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # ── 頂部流程導覽卡與目前總表檔 ──
        hero = QFrame()
        hero.setObjectName('BasicBar')
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(12, 9, 12, 9)
        hl.setSpacing(6)
        flow_lbl = QLabel(
            '<b style="font-size:10.5pt; color:#0f2c4c;">新年度／新專案橋梁總表建置流程</b><br>'
            '<span style="color:#475569; font-size:9pt;">'
            '<b>步驟一</b>（設定縣市欄位 → 建立空白範本 → 導入前期資料）　➜　'
            '<b>步驟二</b>（1. 比對 ID → 2. 建立前期劣化 → 3. 單筆資料修正）　➜　'
            '完成後即可於「⑤ 下橋路徑／匯出」日常同步</span>'
        )
        flow_lbl.setWordWrap(True)
        hl.addWidget(flow_lbl)

        cur_row = QHBoxLayout()
        cur_row.setSpacing(8)
        cur_lbl = QLabel('')
        cur_lbl.setWordWrap(True)
        cur_lbl.setStyleSheet('color:#00549e; font-weight:bold; font-size:9pt;')
        btn_pick_xl = QPushButton('選擇本機 Excel 總表…')
        cur_row.addWidget(QLabel('目前本機總表：'))
        cur_row.addWidget(cur_lbl, 1)
        cur_row.addWidget(btn_pick_xl)
        hl.addLayout(cur_row)
        outer.addWidget(hero)

        # ── 步驟一卡片 ──
        step1_box = QGroupBox('步驟一、初始化新年度總表（依序 1 → 2 → 3 建立與導入）')
        s1_lay = QVBoxLayout(step1_box)
        s1_lay.setContentsMargins(12, 10, 12, 10)
        s1_lay.setSpacing(8)
        s1_desc = QLabel(
            '1. 先依專案縣市需求設定年度、是否含 U=1 及自訂填寫欄位；<br>'
            '2. 建立符合該縣市格式的空白總表範本（.xlsx）；<br>'
            '3. 若有前期（去年）總表，可自選所需欄位並與新建總表欄位進行連結匹配（例：二代系統ID對ID、橋名對橋名）。'
        )
        s1_desc.setWordWrap(True)
        s1_desc.setStyleSheet('color:#334155; font-size:8.9pt;')
        s1_lay.addWidget(s1_desc)

        s1_btns = QHBoxLayout()
        s1_btns.setSpacing(8)
        b_schema = QPushButton('1. 編輯縣市總表與自訂欄位…')
        b_tpl = QPushButton('2. 建立空白總表範本…')
        b_imp = QPushButton('3. 導入前期總表資料…')
        theme.rule(b_schema)
        theme.primary(b_imp)
        for b in (b_schema, b_tpl, b_imp):
            s1_btns.addWidget(b)
        s1_btns.addStretch()
        s1_lay.addLayout(s1_btns)
        outer.addWidget(step1_box)

        # ── 步驟二卡片 ──
        step2_box = QGroupBox('步驟二、建立新一期檢測總表資料（檢核橋名與橋梁 ID 並掃描寫入前期劣化資料）')
        s2_lay = QVBoxLayout(step2_box)
        s2_lay.setContentsMargins(12, 10, 12, 10)
        s2_lay.setSpacing(8)
        s2_desc = QLabel(
            '1. <b>比對橋梁ID與基本資料</b>：自動查詢並補齊缺漏的二代系統 ID，同時核對橋長、淨寬、歷年意見前期淨高等基本資料；<br>'
            '2. <b>建立前期劣化資料</b>：批次唯讀掃描前期定期檢測與維修紀錄並寫入總表（中斷可接續）；<br>'
            '3. <b>單筆資料修正</b>：若個別橋梁 ID 修正或需重跑前期劣化，可單獨指定該座橋重建。'
        )
        s2_desc.setWordWrap(True)
        s2_desc.setStyleSheet('color:#334155; font-size:8.9pt;')
        s2_lay.addWidget(s2_desc)

        s2_status = QLabel('')
        s2_status.setWordWrap(True)
        s2_status.setStyleSheet('color:#475569; font-size:8.8pt;')
        s2_lay.addWidget(s2_status)

        s2_btns = QHBoxLayout()
        s2_btns.setSpacing(8)
        b_ids = QPushButton('1. 比對橋梁ID與基本資料')
        b_prior = QPushButton('2. 建立前期劣化資料')
        b_fix = QPushButton('3. 單筆資料修正…')
        b_missing = QPushButton('缺 ID 的橋')
        for b in (b_ids, b_prior, b_fix, b_missing):
            s2_btns.addWidget(b)
        s2_btns.addStretch()
        s2_lay.addLayout(s2_btns)
        outer.addWidget(step2_box)

        note_lbl = QLabel(
            '提示：步驟二需以本機 Excel 總表作業並先於主視窗左側登入 BMS2 網站（執行期間請勿以 Excel 開啟該檔案）。'
            '建檔完成後，若團隊採用多人共用 Google 試算表，將此建檔完成的 Excel 上傳並部署 Code.gs 即可。'
        )
        note_lbl.setWordWrap(True)
        note_lbl.setStyleSheet('color:#64748b; font-size:8.5pt;')
        outer.addWidget(note_lbl)

        footer = QHBoxLayout()
        footer.addStretch()
        btn_close = QPushButton('關閉')
        btn_close.clicked.connect(dlg.accept)
        footer.addWidget(btn_close)
        outer.addLayout(footer)

        def refresh_dialog_state():
            path = self.list_path()
            cur_lbl.setText(str(path) if (path and path.is_file()) else '尚未選擇本機 Excel 總表（請先執行步驟一或按右側選擇）')
            counts = self.list_status_counts() if (path and path.is_file() and not self.busy) else None
            ready = counts is not None
            if ready:
                total, with_id, built = counts
                missing = total - with_id
                s2_status.setText(f'目前總表統計：共 {total} 座｜已有二代系統ID {with_id} 座｜前期已建檔（序號綠色）{built} 座')
                b_ids.setText('1. 比對橋梁ID與基本資料' + ('（已完成）' if with_id >= total and total else f'（尚缺 {missing} 座）'))
                b_prior.setText('2. 建立前期劣化資料' + ('（已完成）' if built >= total and total else f'（{built}/{total}）'))
                b_missing.setVisible(missing > 0)
                b_missing.setText(f'缺 ID 的橋（{missing} 座）')
            else:
                s2_status.setText('⚠ 請先選擇可讀取的本機 Excel 總表（若檔案開在 Excel 中請先關閉）。' if path else '完成步驟一建立總表後，即可依序執行步驟二。')
                b_ids.setText('1. 比對橋梁ID與基本資料')
                b_prior.setText('2. 建立前期劣化資料')
                b_missing.setVisible(False)
            for b in (b_ids, b_prior, b_fix, b_missing):
                b.setEnabled(ready and not self.busy)

        def _run_and_refresh(fn, close_for_batch=False):
            if close_for_batch:
                dlg.accept()
                fn()
                return
            fn()
            refresh_dialog_state()

        btn_pick_xl.clicked.connect(lambda: _run_and_refresh(self.pick_list_file))
        b_schema.clicked.connect(lambda: _run_and_refresh(self.custom_schema_dialog))
        b_tpl.clicked.connect(lambda: _run_and_refresh(self.create_list_template))
        b_imp.clicked.connect(lambda: _run_and_refresh(self.import_prior_list))
        b_ids.clicked.connect(lambda: _run_and_refresh(lambda: self.batch_basic_ids(), close_for_batch=True))
        b_prior.clicked.connect(lambda: _run_and_refresh(lambda: self.batch_prior_only(), close_for_batch=True))
        b_fix.clicked.connect(lambda: _run_and_refresh(lambda: self.rebuild_prior(), close_for_batch=True))
        b_missing.clicked.connect(lambda: _run_and_refresh(lambda: self.show_missing_ids()))

        refresh_dialog_state()
        dlg.exec()

    def list_mode_changed(self):
        mode = 'google' if self.list_mode_google.isChecked() else 'local'
        self.remember_setting('list_mode', mode)
        self.refresh_list_status()

    def open_bridge_list_target(self):
        """開啟目前設定的橋梁總表（本機 Excel 檔直接開啟；Google 試算表以瀏覽器開啟方便檢核）。"""
        if self.list_is_google():
            profiles = self.google_profiles()
            active = self.google_active()
            profile = dict(profiles.get(active) or {})
            sheet_url = str(profile.get('sheet_url') or '').strip()
            if not sheet_url:
                client = self.google_client()
                if client is None:
                    QMessageBox.information(self, '開啟總表', '尚未設定 Google 試算表連線，請先按「設定 Google 試算表連線…」。')
                    return
                try:
                    res = client.ping()
                    sheet_url = str(res.get('sheet_url') or '').strip()
                except GoogleSyncError:
                    sheet_url = ''
                if sheet_url and active:
                    profile['sheet_url'] = sheet_url
                    profiles[active] = profile
                    self.remember_setting('google_profiles', profiles)
            if not sheet_url:
                entered, ok = QInputDialog.getText(
                    self, '開啟 Google 試算表',
                    '目前尚未記錄試算表檢視網址（更新部署最新版 Code.gs 後會自動帶入）。\n'
                    '請貼上此 Google 試算表的瀏覽器網址（只需貼一次，程式會自動記住）：',
                )
                sheet_url = entered.strip() if ok else ''
                if not sheet_url:
                    return
                if active:
                    profile['sheet_url'] = sheet_url
                    profiles[active] = profile
                    self.remember_setting('google_profiles', profiles)
            QDesktopServices.openUrl(QUrl(sheet_url))
            theme.show_toast(self, '✓ 已在瀏覽器開啟 Google 試算表', kind='info')
            return
        path = self.list_path()
        if path is None or not path.is_file():
            QMessageBox.information(self, '開啟總表', '尚未選擇本機 Excel 總表檔（或檔案已移動），請先選擇總表檔。')
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        theme.show_toast(self, f'✓ 已開啟總表：{path.name}', kind='info')

    def pick_list_file(self):
        start = str(self.list_path().parent if self.list_path() else SHEETS_DIR)
        name, _ = QFileDialog.getOpenFileName(self, '選擇橋梁總表', start, 'Excel 檔 (*.xlsx)')
        if name:
            self.use_list_file(name)

    def use_list_file(self, name):
        self.remember_setting('list_path', str(name))
        self.log(f'橋梁總表：{name}')
        self.refresh_list_status()

    def missing_ids(self):
        """總表中沒有二代系統ID 的橋：[(工作表, 序號, 橋名)]；讀不到總表回傳 None。"""
        path = self.list_path()
        if path is None or not path.is_file():
            return None
        try:
            book = bridge_list.open_book(path)
        except bridge_list.ListError:
            return None
        found = []
        for sheet in book.worksheets:
            for row, ident, name in list_template.bridge_rows(sheet):
                if not ident:
                    serial = sheet.cell(row, 1).value
                    found.append((sheet.title, '' if serial is None else str(serial), name or f'第 {row} 列'))
        return found

    def show_missing_ids(self):
        """列出缺二代系統ID 的橋（工作表、序號、橋名），並提示補齊方式。"""
        found = self.missing_ids()
        if found is None:
            QMessageBox.information(self, '缺 ID 的橋', '讀不到總表檔（請先選擇總表，或關閉開著的 Excel）。')
            return
        if not found:
            QMessageBox.information(self, '缺 ID 的橋', '總表中每座橋都已有二代系統ID。')
            return
        lines, sheet = [], None
        for title, serial, name in found:
            if title != sheet:
                lines.append(f'【{title}】')
                sheet = title
            lines.append(f'　序號 {serial or "—"}　{name}')
        dialog = QDialog(self)
        dialog.setWindowTitle('缺 ID 的橋')
        listing = QPlainTextEdit('\n'.join(lines))
        listing.setReadOnly(True)
        tip = QLabel(f'共 {len(found)} 座沒有二代系統ID。補齊方式：按「比對橋梁ID與基本資料」由程式依橋名查詢'
                     '（同名多座會跳出手動配對），或在總表「二代系統ID」欄手動填入後存檔關閉。')
        tip.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('關閉')
        start_ids = buttons.addButton('比對橋梁ID與基本資料', QDialogButtonBox.ButtonRole.ActionRole)
        start_ids.clicked.connect(lambda: (dialog.accept(), self.batch_basic_ids()))
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(tip)
        layout.addWidget(listing, 1)
        layout.addWidget(buttons)
        dialog.resize(460, 380)
        dialog.exec()

    def list_status_counts(self):
        """總表進度：(座數, 有 ID 座數, 前期已建檔（序號綠色）座數)；讀不到回傳 None。"""
        path = self.list_path()
        if path is None or not path.is_file():
            return None
        try:
            book = bridge_list.open_book(path)
        except bridge_list.ListError:
            return None
        total = with_id = built = 0
        for sheet in book.worksheets:
            heads = {bridge_list.key(c.value): c.column for c in sheet[1] if c.value}
            for row, ident, name in list_template.bridge_rows(sheet):
                total += 1
                with_id += bool(ident)
                built += bridge_list.serial_done(sheet, row, heads)
        return total, with_id, built

    def refresh_list_status(self):
        """更新 ⑥ 寫入總表設定狀態、工作溫度計快取顯示與 ⑤ 條件按鈕「輸出到總表」啟用狀態。"""
        if not hasattr(self, 'list_buttons'):
            return
        is_cloud = self.list_is_google()
        self.list_mode_google.blockSignals(True)
        self.list_mode_local.blockSignals(True)
        self.list_mode_google.setChecked(is_cloud)
        self.list_mode_local.setChecked(not is_cloud)
        self.list_mode_google.blockSignals(False)
        self.list_mode_local.blockSignals(False)
        if hasattr(self, 'list_source_buttons'):
            self.list_source_buttons['choose'].setVisible(not is_cloud)
            self.list_source_buttons['cloud_cfg'].setVisible(is_cloud)
            self.list_source_buttons['cloud_export'].setVisible(is_cloud)
            ready_target = bool(self.google_client()) if is_cloud else bool(self.list_path() and self.list_path().is_file())
            if 'cloud_stats' in self.list_source_buttons:
                self.list_source_buttons['cloud_stats'].setVisible(True)
                self.list_source_buttons['cloud_stats'].setEnabled(ready_target and not self.busy)
            if 'scan_dates' in self.list_source_buttons:
                self.list_source_buttons['scan_dates'].setVisible(True)
                self.list_source_buttons['scan_dates'].setEnabled(ready_target and not self.busy)
            open_btn = self.list_source_buttons.get('open')
            if open_btn is not None:
                open_btn.setText('開啟試算表' if is_cloud else '開啟 Excel')
                open_btn.setEnabled(ready_target)
            names = list(self.google_profiles())
            self.google_pick.blockSignals(True)
            self.google_pick.clear()
            self.google_pick.addItems(names)
            self.google_pick.setCurrentText(self.google_active())
            self.google_pick.blockSignals(False)
            self.google_pick.setVisible(is_cloud and len(names) > 1)
        if is_cloud:
            client = self.google_client()
            ready = client is not None
            self.list_label.setText(f'Google 試算表：{self.google_active()}' if ready else '尚未設定 Google Apps Script 連線（請按「設定 Google 試算表連線…」）')
            self.list_status.setText(self._format_cloud_status_text(client) if ready else '⚠ 尚未設定雲端網址與金鑰')
            cache = self.__dict__.get('_cloud_stats_cache') or {}
            cached_entry = cache.get(getattr(client, 'url', '')) if client else None
            self.render_progress_thermometer(cached_entry, source_label=self.google_active() if ready else '')
            self._update_manual_sync_button()
            return
        path = self.list_path()
        self.list_label.setText(str(path) if path else '尚未選擇本機總表檔（請按「選擇本機 Excel 總表…」或「建立新橋梁總表作業…」）')
        counts = self.list_status_counts() if not self.busy else None
        ready = counts is not None
        if path and not ready and not self.busy:
            self.list_status.setText('⚠ 總表檔讀不到（被移動、刪除或正在 Excel 中開啟），請關閉 Excel 或重新選擇')
        elif ready:
            total, with_id, built = counts
            self.list_status.setText(f'共 {total} 座｜已有二代系統ID {with_id} 座｜前期已建檔（序號綠色）{built} 座（按「檢測進度計算」查看各鄉鎮工作溫度計）')
        else:
            self.list_status.setText('')
        local_cache = self.__dict__.get('_local_stats_cache') or {}
        cached_local = local_cache.get(str(path)) if path else None
        self.render_progress_thermometer(cached_local, source_label=path.stem if path else '')
        self._update_manual_sync_button()

    def _format_cloud_status_text(self, client):
        """組合 Google 試算表狀態與快取的全案完成進度摘要（含同事手填與免檢／已拆除分類）。"""
        cache = self.__dict__.get('_cloud_stats_cache') or {}
        entry = cache.get(getattr(client, 'url', '')) if client else None
        if isinstance(entry, dict) and entry.get('total', 0) > 0:
            total = int(entry['total'])
            exempt = int(entry.get('exempt', 0))
            active_total = int(entry.get('active_total') if entry.get('active_total') is not None else max(total - exempt, 0))
            done = int(entry.get('done', 0))
            done_manual = int(entry.get('done_manual', 0))
            done_program = int(entry.get('done_program') if entry.get('done_program') is not None else max(done - done_manual, 0))
            wpath = int(entry.get('with_path', 0))
            denom = active_total or total
            pct = (done / denom * 100.0) if denom else 0.0
            ts = entry.get('at', '')
            by_sheet = entry.get('by_sheet') or []
            tip_lines = []
            for s in by_sheet:
                s_tot = int(s.get('total', 0))
                s_ex = int(s.get('exempt', 0))
                s_act = int(s.get('active_total') if s.get('active_total') is not None else max(s_tot - s_ex, 0))
                s_done = int(s.get('done', 0))
                s_man = int(s.get('done_manual', 0))
                s_prog = int(s.get('done_program') if s.get('done_program') is not None else max(s_done - s_man, 0))
                s_path = int(s.get('with_path', 0))
                if s_man > 0 or s_ex > 0:
                    extra = f'程式 {s_prog}＋同事 {s_man}' + (f'，免檢 {s_ex}' if s_ex else '') + f'，下橋路徑 {s_path}'
                    tip_lines.append(f"{s['sheet']}：已完成 {s_done}／{s_act} 座（{extra}）")
                else:
                    tip_lines.append(f"{s['sheet']}：已完成 {s_done}／{s_tot} 座（已填下橋路徑 {s_path} 座）")
            tip = '\n'.join(tip_lines)
            if tip and hasattr(self, 'list_status'):
                self.list_status.setToolTip(tip)
            detail = f'；程式 {done_program}＋同事手填 {done_manual}' if done_manual > 0 else ''
            ex_part = f'｜免檢／異動 {exempt} 座' if exempt > 0 else ''
            return (f'☁ 檢測進度：已完成 {done}／{denom} 座（{pct:.1f}%{detail}）{ex_part}｜已填下橋路徑 {wpath} 座'
                    + (f'（更新於 {ts}）' if ts else ''))
        return '☁ 多人共用模式：直接更新 Google 試算表單列，不鎖檔、不破壞版型；按「檢測進度計算」可繪製總體與各鄉鎮進度表。'

    def refresh_cloud_progress(self, force=False):
        """計算目前總表（Google 試算表或本機 Excel）的總體與各鄉鎮檢測進度並更新工作溫度計（Google 附 5 分鐘快取）。"""
        if not self.list_is_google():
            path = self.list_path()
            if not path or not path.is_file():
                if force:
                    QMessageBox.information(self, '檢測進度計算', '請先選擇本機 Excel 總表檔。')
                return None
            if hasattr(self, 'cloud_stats_banner'):
                self.cloud_stats_banner.start(f'正在計算本機總表「{path.name}」各鄉鎮檢測進度…')
            try:
                stats = run_bg(self._compute_local_excel_stats, path)
            except Exception as error:
                self.log(f'本機總表檢測進度計算失敗：{error}')
                if force:
                    QMessageBox.warning(self, '檢測進度計算', f'無法計算本機總表進度：\n{error}')
                return None
            finally:
                if hasattr(self, 'cloud_stats_banner'):
                    self.cloud_stats_banner.finish()
            saved = dict(stats, at=datetime.now().strftime('%H:%M'), _ts=datetime.now())
            self.__dict__.setdefault('_local_stats_cache', {})[str(path)] = saved
            self.render_progress_thermometer(saved, source_label=path.stem)
            if force:
                denom = int(saved.get('active_total') or saved.get('total') or 0)
                done = int(saved.get('done', 0))
                pct = (done / denom * 100.0) if denom else 0.0
                theme.show_toast(self, f'📊 檢測進度：{done}／{denom} 座（{pct:.1f}%）', kind='info')
            return saved

        client = self.google_client()
        if client is None:
            return None
        cache = self.__dict__.setdefault('_cloud_stats_cache', {})
        entry = cache.get(client.url)
        if not force and isinstance(entry, dict) and entry.get('_ts') and (datetime.now() - entry['_ts']).total_seconds() < 300:
            if hasattr(self, 'list_status'):
                self.list_status.setText(self._format_cloud_status_text(client))
            self.render_progress_thermometer(entry, source_label=self.google_active())
            return entry
        if hasattr(self, 'list_status'):
            self.list_status.setText('☁ 正在背景讀取 Google 試算表並計算工作進度溫度計…')
        if hasattr(self, 'cloud_stats_banner'):
            self.cloud_stats_banner.start('☁ 正在讀取 Google 試算表並計算工作進度溫度計…')
        book_name = self._active_book_name()
        sched_dir = self._active_schedule_dir()
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        try:
            def _load_cloud_dashboard():
                catalog = load_list_bridges(google_client=client)
                bridges = catalog.get('bridges') or []
                if bridges:
                    scache = progress_tracker.load_schedule_cache(sched_dir, book_name)
                    metrics = progress_tracker.compute_dashboard_metrics(bridges, scache, schema=schema)
                    return self._metrics_to_legacy_stats(metrics, updated_at=datetime.now().strftime('%H:%M'))
                raw_stats = client.get_stats()
                return dict(raw_stats, at=datetime.now().strftime('%H:%M'), _ts=datetime.now())

            saved = run_bg(_load_cloud_dashboard)
        except GoogleSyncError as error:
            self.log(f'Google 試算表進度查詢失敗：{error}')
            dash = getattr(self, 'progress_dashboard', None)
            if dash is not None and hasattr(dash, 'show_scan_feedback'):
                dash.show_scan_feedback(f'⚠ Google 試算表進度查詢失敗：{error}', kind='error')
            if force:
                QMessageBox.warning(self, '檢測進度計算', f'無法取得雲端進度：\n{error}')
            return None
        finally:
            if hasattr(self, 'cloud_stats_banner'):
                self.cloud_stats_banner.finish()
        cache[client.url] = saved
        if hasattr(self, 'list_status'):
            self.list_status.setText(self._format_cloud_status_text(client))
        self.render_progress_thermometer(saved, source_label=self.google_active())
        if force:
            total = int(saved.get('total', 0))
            exempt = int(saved.get('exempt', 0))
            denom = int(saved.get('active_total') if saved.get('active_total') is not None else max(total - exempt, 0)) or total
            done = int(saved.get('done', 0))
            insp = int(saved.get('inspected', done))
            done_manual = int(saved.get('done_manual', 0))
            pct = (done / denom * 100.0) if denom else 0.0
            insp_pct = (insp / denom * 100.0) if denom else 0.0
            manual_note = f'（含同事手填 {done_manual} 座）' if done_manual > 0 else ''
            theme.show_toast(
                self,
                f'☁ 外業檢測 {insp}/{denom}（{insp_pct:.1f}%）｜系統填寫 {done}/{denom}（{pct:.1f}%）{manual_note}',
                kind='info',
            )
        return saved

    def scan_site_inspect_dates(self, full_rescan: bool = False):
        """從 BMS2 定期檢測進階查詢依日期區間增量掃描各橋檢測完成日期，寫入 user_data\\schedule\\ 與總表動態末欄。"""
        dash = getattr(self, 'progress_dashboard', None)
        if dash is not None and hasattr(dash, 'clear_scan_feedback'):
            dash.clear_scan_feedback()

        def _notify_err(title: str, msg: str, *, kind: str = 'error', log_prefix: str = '[進度掃描錯誤]'):
            self.log(f'{log_prefix} {msg}')
            if dash is not None and hasattr(dash, 'show_scan_feedback'):
                dash.show_scan_feedback(f'⚠ {title}：{msg}', kind=kind)
            QMessageBox.warning(self, title, msg)

        if getattr(self, 'busy', False):
            QMessageBox.information(self, '掃描網站檢測日期', '目前有其他掃描或回填作業正在執行中，請稍候再試。')
            return
        is_cloud = self.list_is_google()
        client = self.google_client() if is_cloud else None
        local_path = self.list_path() if not is_cloud else None
        if is_cloud and client is None:
            _notify_err('掃描網站檢測日期', '請先設定並選擇目標 Google 試算表連線。', kind='warn')
            return
        if not is_cloud and (local_path is None or not local_path.is_file()):
            _notify_err('掃描網站檢測日期', '請先選擇本機 Excel 橋梁總表檔。', kind='warn')
            return
        fetcher = getattr(self, 'fetcher', None)
        if fetcher is None or not hasattr(fetcher, 'search_by_date_range'):
            _notify_err('掃描網站檢測日期', '內嵌網站讀取器尚未就緒，請先確認已開啟並登入 BMS2 網站。', kind='warn')
            return

        book_name = self._active_book_name()
        sched_dir = self._active_schedule_dir()

        # 1. 讀取目前總表橋梁目錄（Google 僅需 1 次呼叫，離線比對大幅省網路）
        try:
            catalog = run_with_progress(
                self,
                '讀取橋梁總表目錄',
                f'正在讀取「{book_name}」橋梁清單以建立比對索引…',
                lambda: load_list_bridges(local_path=local_path, google_client=client),
            )
        except Exception as err:
            _notify_err('讀取總表失敗', str(err))
            return

        bridges = catalog.get('bridges') or []
        if not bridges:
            _notify_err('掃描網站檢測日期', '總表中沒有可比對的橋梁資料列。', kind='warn')
            return

        cache = progress_tracker.load_schedule_cache(sched_dir, book_name)
        start_date, end_date = progress_tracker.next_scan_window(cache, full_rescan=bool(full_rescan))
        is_initial_scan = bool(full_rescan or not str(cache.get('last_scan_date') or '').strip())
        index = progress_tracker.build_bridge_index(bridges)

        self.set_busy(True)
        self.stop_requested = False
        mode_note = '完整掃描並自動偵測開工第一天' if is_initial_scan else '增量掃描'
        self.log(
            f'[進度掃描] 開始掃描「{book_name}」網站檢測日期：{start_date} ～ {end_date}（{mode_note}，總表共 {len(bridges)} 座）'
        )
        dlg = BusyProgressDialog(
            self,
            '掃描網站檢測完成日期',
            f'查詢區間：{start_date} ～ {end_date}（{mode_note}）',
            total=0,
            detail='正在開啟 BMS2 定期檢測進階查詢頁並送出日期區間…',
            on_cancel=self.stop,
        )
        dlg.start()
        if hasattr(self, 'cloud_stats_banner'):
            self.cloud_stats_banner.start(f'正在掃描 BMS2 檢測日期（{start_date} ～ {end_date}）…')

        matched_by_key: dict[str, dict] = {}
        state = {'empty_streak': 0, 'matched_any': False, 'earliest_hit': '', 'early_stopped_first_day': False}

        def _on_page(page_num, total_pages, records, _info):
            page_hits, _unmatched = progress_tracker.match_search_records_to_bridges(records, index)
            if page_hits:
                state['matched_any'] = True
                state['empty_streak'] = 0
                for k, item in page_hits.items():
                    prev = matched_by_key.get(k)
                    if prev is None or str(item.get('inspect_date', '')) > str(prev.get('inspect_date', '')):
                        matched_by_key[k] = item
                    d_txt = str(item.get('inspect_date') or '')
                    if d_txt and (not state['earliest_hit'] or d_txt < state['earliest_hit']):
                        state['earliest_hit'] = d_txt
            elif state['matched_any']:
                state['empty_streak'] += 1

            hit_note = f'累計命中本總表 {len(matched_by_key)} 座' + (
                f'（最早檢測日 {state["earliest_hit"]}）' if state['earliest_hit'] else ''
            )
            eff_total = max(int(total_pages or 1), int(page_num))
            step_msg = f'正在讀取第 {page_num} / {eff_total} 頁（每頁 20 座）'
            dlg.set_step(step_msg, current=page_num, total=eff_total, detail=hit_note)
            if hasattr(self, 'cloud_stats_banner'):
                self.cloud_stats_banner.update_progress(f'{step_msg}｜{hit_note}', current=page_num, total=eff_total)

            # 每掃描完一頁立即寫入詳細紀錄，方便即時掌握掃描進度與日期範圍
            page_dates = sorted(
                str(getattr(r, 'date', '') or '').strip()[:10]
                for r in (records or [])
                if str(getattr(r, 'date', '') or '').strip()
            )
            date_span = (
                f'，本頁日期 {page_dates[0]} ～ {page_dates[-1]}'
                if len(page_dates) >= 2 and page_dates[0] != page_dates[-1]
                else (f'，本頁日期 {page_dates[0]}' if page_dates else '')
            )
            self.log(
                f'[進度掃描] 第 {page_num} / {eff_total} 頁掃描完成：'
                f'本頁讀取 {len(records or [])} 筆、命中本總表 {len(page_hits)} 座（累計 {len(matched_by_key)} 座{date_span}）'
            )

            # 初次掃描自動判讀第一天：命中過本總表橋梁後，連續多頁完全無命中即判定已早於開工第一天，自動停止省流量
            if is_initial_scan and state['matched_any'] and state['empty_streak'] >= progress_tracker.DEFAULT_EARLY_STOP_EMPTY_PAGES:
                state['early_stopped_first_day'] = True
                self.log(
                    f'[進度掃描] 連續 {state["empty_streak"]} 頁無本總表橋梁，判定已早於開工第一天（{state["earliest_hit"]}），自動停止後續翻頁'
                )
                return False
            return not self.stop_requested

        write_lines = []
        write_warn = ''
        try:
            try:
                scan_res = fetcher.search_by_date_range(
                    start_date, end_date,
                    on_page=_on_page,
                    max_pages=250,
                    stopped=lambda: self.stop_requested,
                )
            except SessionExpiredError as err:
                _notify_err('網站登入已逾時', str(err), kind='warn')
                return
            except Exception as err:
                _notify_err('掃描網站檢測日期失敗', f'無法完成網站定期檢測列表掃描：\n{err}')
                return

            # 2. 更新並保存可遷移之 user_data\schedule\{book}.json 快取
            matched_updates = list(matched_by_key.values())
            updated_cache, changed_cnt = progress_tracker.merge_schedule_records(
                cache, matched_by_key, scan_date=end_date,
            )
            cache_path = progress_tracker.save_schedule_cache(sched_dir, book_name, updated_cache)

            # 3. 寫入總表動態末欄「系統檢測完成日期」
            if matched_updates:
                write_msg = f'正在將 {len(matched_updates)} 座橋的「{progress_tracker.INSPECT_DATE_HEADER}」批次寫入總表末欄…'
                write_detail = (
                    'Google 試算表採用單次批次呼叫＋LockService 保護，不影響同事同時編輯'
                    if is_cloud else str(local_path.name)
                )
                dlg.set_step(write_msg, current=0, total=0, detail=write_detail)
                if hasattr(self, 'cloud_stats_banner'):
                    self.cloud_stats_banner.update_progress(write_msg, current=0, total=0)
                try:
                    if is_cloud:
                        wres = run_bg(client.batch_inspect_dates, matched_updates, progress_tracker.INSPECT_DATE_HEADER)
                    else:
                        wres = run_bg(
                            bridge_list.write_inspect_dates, local_path, matched_updates,
                            header=progress_tracker.INSPECT_DATE_HEADER, backup_dir=BACKUP_DIR,
                        )
                    write_lines = list(wres.get('report') or [])
                except GoogleSyncError as gerr:
                    if 'batch_inspect_dates' in str(gerr):
                        write_warn = (
                            '遠端 Google 試算表的 Code.gs 尚未升級至 v6.0.0，因此本次僅更新本機 user_data\\schedule\\ 快取與溫度計，'
                            '尚未寫入雲端末欄「系統檢測完成日期」。\n'
                            '請將 templates\\scripts\\Code.gs（v6.0.0）重新貼入 Apps Script 並部署新版本後再掃描即可寫回雲端。'
                        )
                    else:
                        write_warn = f'寫回 Google 試算表末欄時發生錯誤（本機排程快取已保存）：\n{gerr}'
                except Exception as werr:
                    write_warn = f'寫回本機 Excel 末欄時發生錯誤（本機排程快取已保存）：\n{werr}'
        finally:
            dlg.finish()
            if hasattr(self, 'cloud_stats_banner'):
                self.cloud_stats_banner.finish()
            self.set_busy(False)

        # 4. 立即以最新 schedule 快取重算工作進度溫度計
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        metrics = progress_tracker.compute_dashboard_metrics(bridges, updated_cache, schema=schema)
        saved = self._metrics_to_legacy_stats(metrics, updated_at=datetime.now().strftime('%H:%M'))
        if is_cloud:
            self.__dict__.setdefault('_cloud_stats_cache', {})[client.url] = saved
            if hasattr(self, 'list_status'):
                self.list_status.setText(self._format_cloud_status_text(client))
        else:
            self.__dict__.setdefault('_local_stats_cache', {})[str(local_path)] = saved
        self.render_progress_thermometer(saved, source_label=book_name)
        self.refresh_list_status()

        first_d = updated_cache.get('first_inspect_date') or '—'
        summary_lines = [
            f'掃描區間：{start_date} ～ {end_date}（共掃描 {scan_res.get("pages_scanned", 0)} 頁，網站結果共 {scan_res.get("total_count", 0)} 筆）',
            f'命中本總表：{len(matched_updates)} 座（新增／更新快取 {changed_cnt} 座；已認定開工第一天：{first_d}）',
        ]
        if state['early_stopped_first_day']:
            summary_lines.append('⚡ 已偵測到早於開工第一天且連續無命中，自動提早停止以降低網站負擔。')
        if write_lines:
            summary_lines.extend(write_lines[:6])
        summary_lines.append(f'排程快取已儲存：{cache_path.name}')
        for line in summary_lines:
            self.log(f'[進度掃描] {line}')

        if write_warn:
            if dash is not None and hasattr(dash, 'show_scan_feedback'):
                dash.show_scan_feedback('⚠ 掃描完成但寫回總表末欄失敗：' + write_warn.replace('\n', ' '), kind='warn')
            QMessageBox.warning(self, '掃描完成（總表寫回提醒）', '\n'.join(summary_lines) + '\n\n⚠ ' + write_warn)
        else:
            if dash is not None and hasattr(dash, 'show_scan_feedback'):
                dash.show_scan_feedback(
                    f'✓ 已完成掃描（{start_date} ～ {end_date}，共 {scan_res.get("pages_scanned", 0)} 頁），'
                    f'命中 {len(matched_updates)} 座並更新工作進度溫度計（開工日 {first_d}）',
                    kind='ok',
                )
            theme.show_toast(
                self,
                f'✓ 已更新 {len(matched_updates)} 座檢測日期並重繪工作進度溫度計（開工日 {first_d}）',
                kind='success',
            )
            QMessageBox.information(self, '掃描網站檢測日期完成', '\n'.join(summary_lines))

    def create_list_template(self):
        """步驟 1-2：建立空白總表範本（套用步驟 1 所設定之縣市總表與自訂欄位；工作表名稱可輸入多個）。"""
        if self.list_path() and self.list_path().is_file() and QMessageBox.question(
                self, '建立空白總表範本', f'目前已選擇總表：\n{self.list_path()}\n\n仍要建立新的空白範本嗎？（不會改動目前的總表）') \
                != QMessageBox.StandardButton.Yes:
            return
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        default_sheets = '、'.join(schema.sheets) if (schema and getattr(schema, 'sheets', None)) else '橋梁總表'
        names, ok = QInputDialog.getText(
            self, '建立空白總表範本',
            '工作表名稱（可多個，以、或逗號分隔，例：西螺、莿桐）：',
            text=default_sheets,
        )
        if not ok:
            return
        year = (schema.year if schema and getattr(schema, 'year', None) else None) or roc_year_of(f'{self.this_year()}-01-01')
        default_name = f'{year}年度{schema.name}.xlsx' if (schema and schema.name) else f'{year}年度橋梁總表.xlsx'
        target, _ = QFileDialog.getSaveFileName(self, '儲存空白總表', str(EXPORTED_LISTS_DIR / default_name), 'Excel 檔 (*.xlsx)')
        if not target:
            return
        sheets = split_names(names) or ['橋梁總表']
        if schema is not None:
            from dataclasses import replace
            from ..core.custom_schema import generate_custom_bridge_list
            custom_copy = replace(schema, sheets=sheets, year=year)
            run_with_progress(
                self, '建立空白總表範本', f'正在依「{schema.name}」欄位結構建立空白總表…',
                generate_custom_bridge_list, custom_copy, target,
            )
        else:
            run_with_progress(
                self, '建立空白總表範本', '正在建立標準 38 欄空白總表…',
                list_template.new_template, target, year, sheets,
            )
        self.use_list_file(target)
        QMessageBox.information(
            self, '建立空白總表範本',
            f'已建立：{target}\n\n若有前期總表，請直接按步驟 3「導入前期總表資料…」選定欄位連結匹配導入；\n'
            '或先用 Excel 填入序號／橋梁名稱後，到步驟二檢核橋名與橋梁 ID 並寫入前期劣化資料。',
        )

    def import_prior_list(self):
        """步驟 1-3：導入前期總表資料 — 支援自選要導入的欄位並與新建總表欄位進行連結匹配（如 ID 對 ID、橋名對橋名）。"""
        from PySide6.QtWidgets import QGridLayout, QLineEdit, QListWidget, QListWidgetItem
        from ..core.custom_schema import schema_columns

        year = roc_year_of(f'{self.this_year()}-01-01')
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        schema_heads = [h for h, _w in schema_columns(schema)] if schema is not None else list_template.template_heads(year)

        dlg = QDialog(self)
        dlg.setWindowTitle('導入前期總表資料 — 欄位選擇與連結匹配')
        dlg.resize(900, 680)
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        intro = QLabel(
            '請選擇前期總表 Excel，並設定要連結匹配到新建總表的欄位（例如：二代系統ID → 二代系統ID、橋梁名稱 → 橋梁名稱）。\n'
            '若目標為步驟 2 剛建立的空白範本，會直接將前期勾選欄位帶入；若目標已有橋梁清單，則依連結鍵精準匹配寫入。'
        )
        intro.setWordWrap(True)
        intro.setStyleSheet('color:#334155; font-size:9pt;')
        outer.addWidget(intro)

        # ── 1. 來源與目標設定 ──
        file_card = QFrame()
        file_card.setObjectName('BasicBar')
        fg = QGridLayout(file_card)
        fg.setContentsMargins(10, 8, 10, 8)
        fg.setHorizontalSpacing(8)
        fg.setVerticalSpacing(6)

        prior_edit = QLineEdit()
        prior_edit.setPlaceholderText('選擇前期（去年）橋梁總表 Excel（.xlsx）…')
        btn_pick_prior = QPushButton('選擇前期總表…')

        rb_to_target = QRadioButton('導入至新建／既有目標總表（依連結鍵匹配寫入）')
        rb_to_schema = QRadioButton(f'依目前縣市總表結構直接建立新檔（{schema.name if schema else "標準 38 欄"}）')
        cur_local = self.list_path() if (not self.list_is_google() and self.list_path() and self.list_path().is_file()) else None
        rb_to_target.setChecked(cur_local is not None)
        rb_to_schema.setChecked(cur_local is None)
        mode_grp = QButtonGroup(dlg)
        mode_grp.addButton(rb_to_target)
        mode_grp.addButton(rb_to_schema)

        target_edit = QLineEdit(str(cur_local) if cur_local else '')
        target_edit.setPlaceholderText('選擇步驟 2 建立的新建總表 Excel（.xlsx）…')
        btn_pick_target = QPushButton('選擇目標總表…')

        fg.addWidget(QLabel('前期來源總表'), 0, 0)
        fg.addWidget(prior_edit, 0, 1)
        fg.addWidget(btn_pick_prior, 0, 2)
        fg.addWidget(rb_to_target, 1, 0, 1, 3)
        fg.addWidget(QLabel('新建目標總表'), 2, 0)
        fg.addWidget(target_edit, 2, 1)
        fg.addWidget(btn_pick_target, 2, 2)
        fg.addWidget(rb_to_schema, 3, 0, 1, 3)
        fg.setColumnStretch(1, 1)
        outer.addWidget(file_card)

        # ── 2. 連結匹配鍵與工作表選擇 ──
        key_row = QHBoxLayout()
        key_row.setSpacing(10)
        key_lbl = QLabel('<b>連結匹配鍵：</b>')
        cb_key_id = QCheckBox('二代系統ID')
        cb_key_id.setChecked(True)
        cb_key_code = QCheckBox('橋梁編號')
        cb_key_code.setChecked(True)
        cb_key_name = QCheckBox('橋梁名稱')
        cb_key_name.setChecked(True)
        cb_overwrite = QCheckBox('覆蓋目標總表已有資料')
        cb_overwrite.setToolTip('不勾選＝僅補齊目標總表空白格，保留新總表已填入內容')
        for w in (key_lbl, cb_key_id, cb_key_code, cb_key_name, cb_overwrite):
            key_row.addWidget(w)
        key_row.addStretch()
        outer.addLayout(key_row)

        sheets_row = QHBoxLayout()
        sheets_row.setSpacing(6)
        sheets_row.addWidget(QLabel('導入工作表：'))
        sheets_host = QListWidget()
        sheets_host.setFlow(QListWidget.Flow.LeftToRight)
        sheets_host.setWrapping(True)
        sheets_host.setMaximumHeight(54)
        sheets_row.addWidget(sheets_host, 1)
        outer.addLayout(sheets_row)

        # ── 3. 欄位連結匹配表 ──
        tool_row = QHBoxLayout()
        tool_row.setSpacing(6)
        tool_row.addWidget(QLabel('<b>欄位連結匹配（左側為新建總表欄位，右側指定前期來源欄位）：</b>'))
        tool_row.addStretch()
        btn_check_matched = QPushButton('全選已配對')
        btn_uncheck_all = QPushButton('全不選')
        btn_basic_only = QPushButton('僅勾選基本資料＋下橋路徑')
        for b in (btn_check_matched, btn_uncheck_all, btn_basic_only):
            tool_row.addWidget(b)
        outer.addLayout(tool_row)

        map_table = QTableWidget(0, 3)
        map_table.setHorizontalHeaderLabels(['導入', '新建總表目標欄位', '對應前期總表來源欄位'])
        map_table.verticalHeader().setVisible(False)
        map_table.verticalHeader().setDefaultSectionSize(28)
        map_table.setAlternatingRowColors(True)
        mh = map_table.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        mh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        mh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        map_table.setColumnWidth(0, 52)
        outer.addWidget(map_table, 1)

        state = {'prior_info': None, 'target_heads': list(schema_heads)}

        def refresh_mode_ui():
            to_tgt = rb_to_target.isChecked()
            target_edit.setEnabled(to_tgt)
            btn_pick_target.setEnabled(to_tgt)
            for w in (key_lbl, cb_key_id, cb_key_code, cb_key_name, cb_overwrite):
                w.setEnabled(to_tgt)

        def rebuild_mapping_table():
            t_heads = list(state['target_heads'] or schema_heads)
            p_info = state['prior_info']
            src_heads = list(p_info['all_headers']) if p_info else []
            suggested = list_template.suggest_column_mapping(t_heads, src_heads) if src_heads else {}

            map_table.setRowCount(len(t_heads))
            combo_items = ['（不導入）'] + src_heads
            for r, th in enumerate(t_heads):
                clean_th = str(th).replace('\n', ' ')
                chk_item = QTableWidgetItem('')
                chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                sug = suggested.get(th, '')
                chk_item.setCheckState(Qt.CheckState.Checked if sug else Qt.CheckState.Unchecked)
                chk_item.setData(Qt.ItemDataRole.UserRole, th)
                map_table.setItem(r, 0, chk_item)

                lbl_item = QTableWidgetItem(clean_th)
                lbl_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                map_table.setItem(r, 1, lbl_item)

                combo = QComboBox()
                combo.addItems(combo_items)
                if sug and sug in src_heads:
                    combo.setCurrentText(sug)
                else:
                    combo.setCurrentIndex(0)

                def _on_combo_changed(text, row_idx=r):
                    it = map_table.item(row_idx, 0)
                    if it is not None:
                        it.setCheckState(
                            Qt.CheckState.Unchecked if text == '（不導入）' else Qt.CheckState.Checked
                        )

                combo.currentTextChanged.connect(_on_combo_changed)
                map_table.setCellWidget(r, 2, combo)

        def load_prior_file(path_str):
            if not path_str or not Path(path_str).is_file():
                return
            try:
                info = run_with_progress(
                    dlg, '讀取前期總表欄位', f'正在分析「{Path(path_str).name}」的工作表與欄位…',
                    list_template.inspect_excel_sheets, path_str,
                )
            except Exception as err:
                QMessageBox.warning(dlg, '讀取失敗', f'無法讀取前期總表：{err}')
                return
            state['prior_info'] = info
            sheets_host.clear()
            for sname in info['sheets']:
                it = QListWidgetItem(sname)
                it.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                it.setCheckState(Qt.CheckState.Checked)
                sheets_host.addItem(it)
            rebuild_mapping_table()

        def load_target_file(path_str):
            if not path_str or not Path(path_str).is_file():
                state['target_heads'] = list(schema_heads)
                rebuild_mapping_table()
                return
            try:
                info = run_with_progress(
                    dlg, '讀取目標總表欄位', f'正在讀取「{Path(path_str).name}」的表頭欄位…',
                    list_template.inspect_excel_sheets, path_str,
                )
            except Exception as err:
                QMessageBox.warning(dlg, '讀取失敗', f'無法讀取目標總表：{err}')
                return
            if info['all_headers']:
                state['target_heads'] = info['all_headers']
            rebuild_mapping_table()

        def pick_prior():
            start = str(self.list_path().parent if self.list_path() else SHEETS_DIR)
            chosen, _ = QFileDialog.getOpenFileName(dlg, '選擇前期總表 Excel', start, 'Excel 檔 (*.xlsx)')
            if chosen:
                prior_edit.setText(chosen)
                load_prior_file(chosen)

        def pick_target():
            start = str(Path(target_edit.text()).parent if target_edit.text().strip() else EXPORTED_LISTS_DIR)
            chosen, _ = QFileDialog.getOpenFileName(dlg, '選擇新建目標總表 Excel', start, 'Excel 檔 (*.xlsx)')
            if chosen:
                target_edit.setText(chosen)
                rb_to_target.setChecked(True)
                load_target_file(chosen)

        def check_matched():
            for r in range(map_table.rowCount()):
                combo = map_table.cellWidget(r, 2)
                it = map_table.item(r, 0)
                if it is not None and combo is not None:
                    it.setCheckState(Qt.CheckState.Checked if combo.currentIndex() > 0 else Qt.CheckState.Unchecked)

        def uncheck_all():
            for r in range(map_table.rowCount()):
                it = map_table.item(r, 0)
                if it is not None:
                    it.setCheckState(Qt.CheckState.Unchecked)

        def check_basic_only():
            keep_words = ('序號', '二代系統', '橋梁編號', '橋梁名稱', '道路等級', '路線', '跨數', '橋長', '淨寬', '跨越', '下橋路徑', '輔助設備', '淨高')
            for r in range(map_table.rowCount()):
                combo = map_table.cellWidget(r, 2)
                it = map_table.item(r, 0)
                if it is None or combo is None:
                    continue
                th = str(it.data(Qt.ItemDataRole.UserRole) or '')
                ok = combo.currentIndex() > 0 and any(w in th for w in keep_words) and '本期' not in th
                it.setCheckState(Qt.CheckState.Checked if ok else Qt.CheckState.Unchecked)

        btn_pick_prior.clicked.connect(pick_prior)
        btn_pick_target.clicked.connect(pick_target)
        rb_to_target.toggled.connect(lambda _on: (refresh_mode_ui(), load_target_file(target_edit.text().strip()) if rb_to_target.isChecked() else load_target_file('')))
        btn_check_matched.clicked.connect(check_matched)
        btn_uncheck_all.clicked.connect(uncheck_all)
        btn_basic_only.clicked.connect(check_basic_only)

        # 底部動作按鈕
        footer = QHBoxLayout()
        footer.addStretch()
        btn_cancel = QPushButton('取消')
        btn_run = QPushButton('▶ 開始導入並另存…')
        theme.primary(btn_run)
        btn_cancel.clicked.connect(dlg.reject)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_run)
        outer.addLayout(footer)

        def do_import():
            prior_path = prior_edit.text().strip()
            if not prior_path or not Path(prior_path).is_file():
                QMessageBox.information(dlg, '導入前期總表資料', '請先選擇前期來源總表 Excel。')
                return
            to_tgt = rb_to_target.isChecked()
            tgt_path = target_edit.text().strip() if to_tgt else ''
            if to_tgt and (not tgt_path or not Path(tgt_path).is_file()):
                QMessageBox.information(dlg, '導入前期總表資料', '請選擇步驟 2 建立的目標總表 Excel，或改選「依目前縣市總表結構直接建立新檔」。')
                return

            sel_sheets = [
                sheets_host.item(i).text()
                for i in range(sheets_host.count())
                if sheets_host.item(i).checkState() == Qt.CheckState.Checked
            ]
            if not sel_sheets:
                QMessageBox.information(dlg, '導入前期總表資料', '請至少勾選一個要導入的工作表。')
                return

            col_map = {}
            for r in range(map_table.rowCount()):
                it = map_table.item(r, 0)
                combo = map_table.cellWidget(r, 2)
                if it is not None and combo is not None and it.checkState() == Qt.CheckState.Checked and combo.currentIndex() > 0:
                    th = str(it.data(Qt.ItemDataRole.UserRole) or '')
                    col_map[th] = combo.currentText()
            if not col_map:
                QMessageBox.information(dlg, '導入前期總表資料', '請至少勾選並連結一個前期來源欄位。')
                return

            mkeys = tuple(
                name for name, cb in (('二代系統ID', cb_key_id), ('橋梁編號', cb_key_code), ('橋梁名稱', cb_key_name))
                if cb.isChecked()
            ) or ('二代系統ID', '橋梁名稱')

            default_out = str(
                Path(tgt_path) if tgt_path else Path(prior_path).with_name(f'{year}年度橋梁總表.xlsx')
            )
            out_path, _ = QFileDialog.getSaveFileName(dlg, '另存導入後的新總表', default_out, 'Excel 檔 (*.xlsx)')
            if not out_path:
                return
            if Path(out_path).resolve() == Path(prior_path).resolve():
                QMessageBox.information(dlg, '導入前期總表資料', '請另存成新檔，不要覆蓋原始前期總表。')
                return

            try:
                report = run_with_progress(
                    dlg, '導入前期總表資料', '正在依連結欄位匹配並寫入新總表…',
                    list_template.import_prior_mapped,
                    prior_path, out_path, state['target_heads'], col_map,
                    target_template_path=tgt_path or None,
                    selected_sheets=sel_sheets,
                    match_keys=mkeys,
                    year=year,
                    overwrite_existing=cb_overwrite.isChecked(),
                    detail=f'已連結 {len(col_map)} 個欄位，請稍候',
                )
            except Exception as err:
                QMessageBox.warning(dlg, '導入前期總表資料', f'導入失敗：{err}')
                return

            for line in report:
                self.log(f'導入前期總表：{line}')
            self.use_list_file(out_path)
            QMessageBox.information(
                dlg, '導入前期總表資料完成',
                f'已儲存至：{out_path}\n\n' + '\n'.join(report)
                + '\n\n下一步：步驟二「建立新一期檢測總表資料」（檢核橋名與橋梁 ID 並掃描寫入前期劣化資料）。',
            )
            dlg.accept()

        btn_run.clicked.connect(do_import)
        refresh_mode_ui()
        if cur_local:
            load_target_file(str(cur_local))
        else:
            rebuild_mapping_table()
        dlg.exec()

    def batch_basic_ids(self, sheet_name=None, ask=True, restart=False):
        """步驟 2：比對橋梁ID與基本資料（只讀基本資料）。沒有 ID 的依橋名查詢寫回 ID；同名多座或查無的最後手動配對。"""
        path = self.list_ready(ask)
        if path is None:
            return {}
        try:
            book = bridge_list.open_book(path)
        except bridge_list.ListError as error:
            if ask:
                QMessageBox.warning(self, '橋梁總表', str(error))
            return {}
        if sheet_name is None:
            names = ['（全部工作表）'] + [n for n in book.sheetnames if n != list_template.GUIDE_SHEET]
            sheet_name, ok = QInputDialog.getItem(self, '比對橋梁ID與基本資料', '處理哪個工作表：', names, 0, False)
            if not ok:
                return {}
        sheets = ([n for n in book.sheetnames if n != list_template.GUIDE_SHEET]
                  if sheet_name in ('（全部工作表）', '') else [sheet_name])
        rows = [(sheet, ident, name) for sheet in sheets for _, ident, name in list_template.bridge_rows(book[sheet])]
        missing = [r for r in rows if not r[1]]
        if ask:
            box = QMessageBox(self)
            box.setWindowTitle('比對橋梁ID與基本資料')
            if missing:
                box.setText(f'共 {len(rows)} 座，沒有二代系統ID {len(missing)} 座。\n依橋名查詢並寫回 ID、核對基本資料（唯讀）；'
                            '同名多座或查無的，最後跳出手動配對。期間請勿開啟總表檔。')
                go = box.addButton(f'只處理沒有 ID 的（{len(missing)} 座）', QMessageBox.ButtonRole.AcceptRole)
            else:
                box.setText(f'共 {len(rows)} 座都已有二代系統ID（此步驟已完成）。\n要重新核對全部橋梁的基本資料嗎？')
                go = None
            again = box.addButton(f'全部重新核對（{len(rows)} 座）', QMessageBox.ButtonRole.DestructiveRole)
            box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() not in (go, again) or box.clickedButton() is None:
                return {}
            restart = box.clickedButton() is again
        jobs = [(ident, name) for _, ident, name in rows if restart or not ident]
        only = sheets[0] if len(sheets) == 1 else None
        results = self.run_list_batch(jobs, '比對橋梁ID與基本資料', ask, path, book, only, basic=True) if jobs else {}
        self.refresh_list_status()
        return results

    def list_ready(self, ask):
        path = self.list_path()
        if path is None or not path.is_file():
            if ask:
                QMessageBox.information(self, '橋梁總表', '請先在「⑥ 同步到橋梁總表」選擇總表檔。')
            return None
        if self.busy:
            if ask:
                QMessageBox.information(self, '橋梁總表', '程式正在處理其他工作，完成後再同步。')
            return None
        return path

    def history_records(self, inventory):
        return parse_history(self.fetcher.get(history_url(inventory)))

    def repair_sources(self, inventory, bridge, history, before_year):
        """歷年維修紀錄（唯讀）＋前期以前維修那次檢測的缺失（找原本位置；已建檔的沿用）。"""
        try:
            repairs = parse_repairs(self.fetcher.get(repair_url(inventory)))
        except (FetchError, PermissionError) as error:          # 讀不到維修紀錄不影響其他欄位
            self.log(f'橋梁總表：讀取歷年維修紀錄失敗（{error}），過去維修紀錄不更新')
            return None, {}
        if repairs:
            self.save_repair_records(bridge, repairs)
        triggers = {}
        for record in repairs:
            if record.year is None or not before_year or record.year >= before_year or record.inspect_date in triggers:
                continue
            found = next((r for r in history if r.date == record.inspect_date and r.edit_url), None)
            if found is None:
                continue
            try:
                scan, message = self.cached_scan(found, bridge, repair_trigger=True)
            except (FetchError, PermissionError, ValueError) as error:
                self.log(f'橋梁總表：{record.year}年維修前的檢測 {found.date} 讀取失敗：{error}')
                continue
            self.log(f'橋梁總表：{record.year}年維修前的檢測 {found.date}：{message}')
            triggers[record.inspect_date] = defects_from_scan(scan, '維修前')
        return repairs, triggers

    def save_repair_records(self, bridge, repairs):
        """有維修紀錄的橋：把讀到的歷年維修紀錄存一份到 pre-brigdedata\\brigde-repair\\{日期}-{橋名}-維修紀錄.json（只存檔）。"""
        from dataclasses import asdict, is_dataclass
        from ..core.storage import PRIOR_FOLDER, REPAIR_FOLDER
        try:
            header = {'所在地': str(getattr(self, 'place', '') or '')}        # 不在總表內時用網站的所在鄉區
            folder = self.store_folder(PRIOR_FOLDER, getattr(self, 'login_agency', ''), header=header) / REPAIR_FOLDER
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime('%Y-%m-%d')
            rows = [asdict(r) if is_dataclass(r) else dict(getattr(r, '__dict__', {})) for r in repairs]
            atomic_write_json(folder / self.safe_name(f'{stamp}-{bridge}-維修紀錄.json'),
                              {'bridge': bridge, 'saved_at': stamp, 'repairs': rows}, indent=2, ensure_ascii=False, default=str)
        except (OSError, TypeError, ValueError) as error:
            self.log(f'維修紀錄存檔失敗：{error}')

    def list_header(self, head):
        """總表用的本期表頭：橋下有無堆放雜物、是否疑似鹽害橋梁網站還沒填時，用 ③ 畫面上的值（預設帶前期），再沒有用前期。"""
        head = dict(head)
        shown = self.basic_values() if hasattr(self, 'basic_inputs') else {}
        for key in ('橋下有無堆放雜物', '是否疑似鹽害橋梁'):
            if not str(head.get(key, '') or '').strip():
                head[key] = shown.get(key) or self.prior_header.get(key, '')
        return head

    def photos_uploaded(self, inventory, basic, date, agency=''):
        """網站照片簿（唯讀）是否已有本年度六張基本照片：任一版本（跨水橋／陸橋／雲林縣）的六個標題都在就算；
        讀不到回傳 None（總表不填）。"""
        year = str(date or '')[:4] or self.this_year()
        try:
            photos = parse_photo_list(self.fetcher.get(photo_list_url(inventory)))
        except (FetchError, PermissionError, ValueError):
            return None
        return six_uploaded(photos, year)

    def photos_done(self, name):
        bridge = self.photo_bridge or {}
        slots = self.photo_panel.plan.slots if bridge.get('name') == name else []
        return bool(slots) and all(s.status.startswith(('已上傳', '網站已有')) for s in slots)

    def session_pending(self):
        """還沒完成的步驟（橋名上綠色的條件是 ①②③ 都完成）；全部完成回傳空清單。"""
        if not self.pairs:
            return ['尚未開啟橋梁']
        pending = []
        skipped = getattr(self.review, 'skipped', {}) or {}
        todo = 0 if 'fix' in skipped else sum(1 for p in self.pairs if self.needs_attention(p))
        if todo:
            pending.append(f'① 還有 {todo} 筆待處理或未確認')
        counts = {}
        for item in ([] if 'fix' in skipped else self.fill_items):     # 人工認可已完成：①② 不再檢查
            counts[item.status] = counts.get(item.status, 0) + 1
        for status, text in ((READY, '可送出未送出'), (FILL_PENDING, '送出待確認'), (FAILED, '送出失敗'), (REVIEW, '需確認')):
            if counts.get(status):
                pending.append(f'② 還有 {counts[status]} 筆{text}')
        written = bool(self.fill_log) and self.fill_log.get(OPINION_KEY).get('status') == DONE
        if not written and 'opinion' not in skipped and not str(self.current_header.get('檢測員意見', '') or '').strip():
            pending.append('③ 檢測員意見尚未寫入網站')                # 網站已有意見（手動寫入）也算完成
        return pending

    def skip_button(self, step):
        button = QPushButton(SKIP_TEXT[step][0])
        button.setMinimumWidth(40)
        button.setToolTip('不需要再修改、送出：直接認可這些步驟已完成（例：其他人已在網站處理完成），'
                          '之後可直接比對資料輸出、同步橋梁總表；再按一次取消認可' if step == 'fix' else
                          '檢測員意見已由其他人寫好（或不需由本程式寫入）：直接認可 ③ 已完成；再按一次取消認可')
        button.clicked.connect(lambda: self.skip_step(step))
        return button

    def _confirm_skip_fix_dialog(self, issues):
        """按下「認可已完成（跳過①②）」時的輔助檢核視窗：列出本期漏填／空白欄位，並說明後續模糊比對與不自動同步規則。"""
        total_cur = sum(1 for p in self.pairs if p.current is not None)
        dlg = QDialog(self)
        dlg.setWindowTitle('認可已完成（跳過①②）— 本期漏填／空白輔助檢核')
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        banner = QFrame()
        banner.setObjectName('WarnBanner' if issues else 'NextBanner')
        b_lay = QVBoxLayout(banner)
        b_lay.setContentsMargins(12, 8, 12, 8)
        if issues:
            b_lbl = QLabel(
                f'<b>⚠ 輔助檢核發現 {len(issues)}／{total_cur} 筆本期缺失有漏填或空白欄位</b><br>'
                '<span style="color:#6b4400;">雙擊下方任一列可直接關閉視窗並跳回該筆檢查補填；若確認無須修改仍可直接認可繼續。</span>'
            )
            b_lbl.setStyleSheet('color:#8a4500; border:none;')
        else:
            b_lbl = QLabel(
                f'<b>✓ 已檢核本期全部 {total_cur} 筆缺失：所有必填欄位（DERU、類型、位置、工法、數量、單位、單價、備註）皆完整無漏填</b>'
            )
            b_lbl.setStyleSheet('color:#1b5e20; border:none;')
        b_lbl.setWordWrap(True)
        b_lay.addWidget(b_lbl)
        layout.addWidget(banner)

        jumped = {'pair': None}
        if issues:
            tbl = QTableWidget(len(issues), 4)
            tbl.setHorizontalHeaderLabels(('構件', '編號', '漏填／空白項目', '目前備註'))
            tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            tbl.setAlternatingRowColors(True)
            tbl.verticalHeader().setVisible(False)
            tbl.verticalHeader().setDefaultSectionSize(28)
            hh = tbl.horizontalHeader()
            hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            bold_font = QFont()
            bold_font.setBold(True)
            for r, issue in enumerate(issues):
                it0 = QTableWidgetItem(issue.component or '—')
                it1 = QTableWidgetItem(issue.code or '—')
                it1.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                it2 = QTableWidgetItem('、'.join(issue.missing))
                it2.setFont(bold_font)
                it2.setForeground(QColor('#b91c1c'))
                it3 = QTableWidgetItem(issue.remark or '（空白）')
                if not issue.remark:
                    it3.setForeground(QColor('#94a3b8'))
                tbl.setItem(r, 0, it0)
                tbl.setItem(r, 1, it1)
                tbl.setItem(r, 2, it2)
                tbl.setItem(r, 3, it3)

            def jump_to(row, _col):
                if 0 <= row < len(issues):
                    jumped['pair'] = issues[row].pair
                    dlg.reject()

            tbl.cellDoubleClicked.connect(jump_to)
            layout.addWidget(tbl, 1)

        info = QFrame()
        info.setObjectName('BasicBar')
        i_lay = QVBoxLayout(info)
        i_lay.setContentsMargins(12, 8, 12, 8)
        i_lbl = QLabel(
            '<b>認可後作業模式說明：</b><br>'
            '1. <b>不修改網站缺失</b>：③ 填寫意見將直接依照網站目前已填好的資料產生，方便快速完成意見與下橋路徑。<br>'
            '2. <b>⑤ 匯出改採「最大化模糊比對」</b>：針對可判讀資料盡量自動配對，照常產出前後期總表、U值變化、新增劣化、未建（漏建）劣化供自行核對。<br>'
            '3. <b>不自動同步橋梁總表</b>：為避免未經人工核對的模糊比對結果直接覆寫總表，輸出比對 Excel 後<b>不會</b>自動同步總表（下橋路徑仍可於 ⑤ 單獨寫入）。'
        )
        i_lbl.setWordWrap(True)
        i_lbl.setStyleSheet('color:#334155; font-size:9pt;')
        i_lay.addWidget(i_lbl)
        layout.addWidget(info)

        cancel_btn = QPushButton('返回檢查' if issues else '取消')
        ok_btn = QPushButton('仍直接認可已完成（跳過①②）' if issues else '確認認可已完成（跳過①②）')
        theme.primary(ok_btn)
        cancel_btn.clicked.connect(dlg.reject)
        ok_btn.clicked.connect(dlg.accept)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        layout.addLayout(btns)
        dlg.resize(740, 480 if issues else 260)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        return accepted, jumped['pair']

    def skip_step(self, step, ask=True):
        """認可已完成／取消認可：記在審查紀錄（重新開啟仍有效）；橋名完成判斷、分頁 ✓ 都以此為準。
        認可 ①② 時先執行本期漏填／空白輔助檢核；認可後 ③ 依網站實際填寫資料產生意見，⑤ 採最大化模糊比對輸出且不自動同步總表。"""
        if not self.pairs:
            return False
        skipped = self.review.skipped
        label = '①核對與修改、②送出資料' if step == 'fix' else '③檢測員意見'
        if step in skipped:
            if ask and QMessageBox.question(self, '取消認可', f'取消「{label}」的人工認可，恢復依實際進度判斷？') \
                    != QMessageBox.StandardButton.Yes:
                return True
            skipped.pop(step)
            if step == 'fix' and not self.review.opinion.get('items'):
                self.opinion_items = []
            self.log(f'取消認可：{label}')
        else:
            if step == 'fix' and ask:
                issues = audit_current_defects(self.pairs, self.review)
                ok, jump_pair = self._confirm_skip_fix_dialog(issues)
                if jump_pair is not None:
                    self.set_overall_filter('全部')
                    self.tabs.setCurrentWidget(self.check_page)
                    for idx, p in enumerate(self.visible):
                        if p.key == jump_pair.key:
                            self.open_card(idx)
                            break
                    return False
                if not ok:
                    return False
                if issues:
                    self.log(f'認可前輔助檢核：發現 {len(issues)} 筆缺失有漏填／空白（使用者仍選擇直接認可）')
                else:
                    self.log('認可前輔助檢核：本期所有缺失必填欄位皆完整無漏填')
            elif ask and QMessageBox.question(
                    self, '認可已完成', f'直接認可「{label}」已完成，不再修改、送出？\n'
                    '（程式不會修改網站；適用於其他人已處理完成的橋）') \
                    != QMessageBox.StandardButton.Yes:
                return False
            skipped[step] = datetime.now().isoformat(timespec='seconds')
            if step == 'fix' and not self.review.opinion.get('items'):
                self.opinion_items = []
            self.log(f'人工認可已完成：{label}（跳過流程；匯出將採最大化模糊比對且不自動同步總表）'
                     if step == 'fix' else f'人工認可已完成：{label}（跳過流程）')
            if step == 'fix' and ask:
                theme.show_toast(self, '✓ 已認可 ①②（意見依網站現值，匯出採模糊比對且不自動同步總表）', kind='info', ms=3600)
        self.review.save(self.review_file)
        self.update_step_badges()
        self.refresh_list_status()
        return step in skipped

    def refresh_skip_buttons(self):
        skipped = getattr(self.review, 'skipped', {}) or {}
        for key, step in (('skip_fix', 'fix'), ('skip_fix2', 'fix'), ('skip_opinion', 'opinion')):
            button = self.buttons.get(key)
            if button is not None:
                button.setText(SKIP_TEXT[step][1 if step in skipped else 0])
                button.setEnabled(bool(self.pairs) and not self.busy)

    def session_done(self):
        """①②③ 都完成：沒有待處理／未確認、填寫清單沒有未送出或待確認、網站已有檢測員意見。"""
        return not self.session_pending()

    def check_script_version(self, client):
        """每次執行對同一個 Apps Script 網址只檢查一次 Code.gs 版本；太舊回傳 [提醒]，讀不到不影響同步。"""
        checked = self.__dict__.setdefault('_script_checked', set())
        key = getattr(client, 'url', '') or id(client)
        if key in checked or not hasattr(client, 'ping'):
            return []
        checked.add(key)
        try:
            warn = script_version_warning(client.ping(), 'Code.gs')
        except GoogleSyncError as error:
            self.log(f'Google 試算表：讀不到 Code.gs 版本（{error}）')
            return []
        if warn:
            self.log(f'⚠ {warn}')
        return [f'⚠ {warn}'] if warn else []

    def sync_bridge_list(self, ask=True):
        """把目前開啟的橋同步到清單（本期已建立；支援本機 Excel 與 Google 試算表）。"""
        is_cloud = self.list_is_google()
        client = self.google_client() if is_cloud else None
        path = None if is_cloud else self.list_ready(ask)
        if is_cloud and client is None:
            if ask:
                QMessageBox.information(self, 'Google 試算表', '尚未設定 Google Apps Script 網址與金鑰，請先按「設定雲端連線…」。')
            return False
        if (not is_cloud and path is None) or not self.pairs:
            return False
        head, name = self.current_header, self.current_header.get('橋梁名稱', '')
        self.set_busy(True)
        bridge_list.take_problems()
        target_label = 'Google 試算表' if is_cloud else '本機 Excel 總表'
        prog = BusyProgressDialog(
            self, f'同步至{target_label}', f'正在整理「{name}」前後期與基本資料…',
            total=3, detail='步驟 1/3：讀取網站最新基本資料與照片狀態',
        ).start()
        try:
            # Google 總表：前期已在導入的 Excel 中建好，只寫本期與基本資料核對（不重讀歷史、維修紀錄、更早的檢測）
            history = [] if is_cloud else self.history_records(self.inventory)
            prior_year, now_year = roc_year_of(self.prior_header.get('檢測日期')), roc_year_of(head.get('檢測日期'))
            entries = {e.key: e for e in entries_from(self.pairs, self.review, self.planned_values)}
            # 前期觀測劣化以前期為主：前期有、本期仍存在的缺失，用前期的敘述（套 Excel 規則修正）、前期 U、前期年份
            still = [p.prior for p in self.pairs if p.prior is not None and p.current is not None]
            prior_items = bridge_list.prior_items(still, prior_year, self.rules)
            new_items, repaired_now = [], []
            for pair in self.pairs:
                entry = entries.get(pair.key) if pair.current is not None else None
                if pair.prior is None and entry is not None:
                    new_items.append((entry, now_year))
                elif pair.current is None and pair.prior is not None and (pair.kind == KIND_REPAIRED or pair.prior.repaired):
                    line = bridge_list.member_lines([bridge_list.corrected(pair.prior, self.rules)])[0]
                    repaired_now.append((now_year, f'{line}（{now_year}年{repaired_note(pair.prior)}）'))
            current_scan = self.read_scan(head.get('檢測日期', ''), name, '檢測')
            repairs, triggers = (None, {}) if is_cloud else self.repair_sources(self.inventory, name, history, prior_year)
            prog.set_step(f'正在核對「{name}」網站基本資料…', 1, 3, detail='步驟 2/3：比對橋長、淨寬、護欄高度與基本照片')
            basic = parse_basic_data(self.fetcher.get(basic_urls(self.inventory)['basic'])).values   # 基本資料一律重讀核對
            later = [(prior_year, p.prior) for p in self.pairs if p.prior is not None] + \
                    [(now_year, p.current) for p in self.pairs if p.current is not None]
            head = self.list_header(head)
            photos = True if self.photos_done(name) else self.photos_uploaded(self.inventory, basic, head.get('檢測日期', ''),
                                                                    head.get('管理機關', ''))
            sources = bridge_list.Sources(
                self.inventory, head, basic, prior_items, new_items, list(entries.values()), repairs, repaired_now,
                later, prior_year, triggers, bridge_list.heights_value(self.prior_header.get('檢測員意見')),
                bridge_list.heights_value(head.get('檢測員意見')), bridge_list.railing_height(current_scan),
                photos, self.session_done())
            sources.access_path, sources.access_aux = self.access_texts()
            sources.uninspected = bridge_list.uninspected_lines(getattr(self, 'prior_scan', None), prior_year)
            sources.special_note = self.access_note.text().strip() if hasattr(self, 'access_note') else ''
            sources.custom_values = self.export_custom_values_map() if hasattr(self, 'export_custom_values_map') else {}
            sources.current_only = is_cloud
            sources.deck = '' if is_cloud else self.read_deck(self.inventory, name)
            prog.set_step(f'正在將「{name}」寫入{target_label}…', 2, 3, detail='步驟 3/3：寫入資料並核對變動欄位，請勿關閉視窗')
            report = run_bg(client.sync_bridge, sources) if is_cloud else run_bg(bridge_list.write, path, sources, BACKUP_DIR)
            prog.set_step(f'已完成寫入{target_label}', 3, 3)
            if is_cloud:
                report[1:1] = self.check_script_version(client)
                for cache_name in ('_cloud_stats_cache', '_google_catalog_cache'):
                    cache = self.__dict__.get(cache_name)
                    if isinstance(cache, dict):
                        cache.pop(client.url, None)
            from ..core.list_fields import audit_before_sync
            for w in audit_before_sync(self.pairs, self.review, head, current_year=self.this_year(), planned=self.planned_values):
                report.append(f'⚠ 品質快檢提醒：{w}')
            report += [f'⚠ 套用規則修正敘述失敗，這筆用網站原本的敘述寫入：{p}' for p in bridge_list.take_problems()]
            changed = [line for line in report if '與系統' in line and '不同' in line]
            if changed:                                  # 基本資料有變動（例：護欄重建、橋長修正）：提醒人工確認
                report.insert(1, f'⚠ 基本資料有 {len(changed)} 欄與網站不同（已標橘底、加附註，未覆寫）：請確認後手動修改總表')
            pending = self.session_pending()
            if is_cloud:
                report.insert(1, '①②③ 都已完成：填入「系統填寫完成」日期，橋名顯示為黃色' if not pending else
                              '橋名尚未標記系統填寫完成（①②③ 都完成才會填入完成日期）：' + '；'.join(pending))
            else:
                report.insert(1, '①②③ 都已完成：填入「系統填寫完成」日期，橋名改為綠色' if not pending else
                              '橋名尚未改綠色（①②③ 都完成才會）：' + '；'.join(pending))
        except (FetchError, PermissionError, ValueError, bridge_list.ListError, Stopped) as error:
            prog.finish()
            self.log(f'橋梁總表同步失敗：{error}')
            if ask:
                QMessageBox.warning(self, '橋梁總表', str(error))
            return False
        finally:
            prog.finish()
            self.set_busy(False)
        self.show_list_report(report, ask)
        return True

    def add_report_data(self, sources, name, prior_year):
        """判讀結果資料夾有這座橋本年度的比對 Excel（自己或其他人用 ⑤ 輸出的）：一併寫入本期資料——
        前期觀測劣化改為前期有、本期仍存在的，加上本期新增、已維修、本期淨高。"""
        report = next((r for r in map(bridge_list.read_report, bridge_list.report_files(self.output_dir, name))
                       if r is not None and r.current_date.startswith(self.this_year())), None)
        if report is None:
            return False
        now_year = roc_year_of(report.current_date)
        rules = self.rules
        sources.prior_items = bridge_list.prior_items(report.prior_still, prior_year, rules)
        sources.new_items = [(bridge_list.corrected(d, rules), now_year) for d in report.new]
        sources.current_entries = [bridge_list.corrected(d, rules) for d in report.current]
        sources.repaired_now = [(now_year, bridge_list.member_lines([bridge_list.corrected(d, rules)])[0] +
                                 f'（{now_year}年{repaired_note(d)}）') for d in report.repaired]
        sources.later_defects += [(now_year, d) for d in report.current]
        sources.current_height = report.height
        sources.access_path, sources.access_aux = report.access_path, report.access_aux
        sources.header = dict(sources.header, 檢測日期=report.current_date)
        self.log(f'橋梁總表：{name} 使用判讀結果的比對資料 {report.path.name}（本期 {report.current_date}）寫入本期資料')
        return True

    def list_sources(self, inventory, name, basic=False):
        return self.basic_only_sources(inventory, name) if basic else self.prior_only_sources(inventory, name)

    def store_span_table(self, inventory, structures):
        """橋孔資料表（各孔跨距、全寬）補存到剛存的基本資料檔，供「建立前期資料(分跨)」離線輸出各跨全寬。"""
        path = getattr(self, '_last_basic_file', None)
        if not structures or not path or getattr(self, '_last_basic_inventory', '') != str(inventory):
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                data['structures'] = structures
                atomic_write_json(path, data, indent=2, ensure_ascii=False)
        except (OSError, ValueError) as error:
            self.log(f'基本資料檔補存橋孔資料表失敗：{error}')

    def read_deck(self, inventory, name=''):
        """橋面板厚（橋梁總表）：構件 → 橋孔資料表 → 各孔橋面板明細（只讀）。讀不到回傳空白，不影響其他欄位。"""
        if not inventory:
            return ''
        try:
            found = deck_thickness(inventory, self.fetcher.get, self.fetcher.call)
        except (Stopped, SessionExpiredError):
            raise
        except Exception as error:                     # 讀不到橋面板厚不影響其他欄位
            self.log(f'橋梁總表：{name or inventory} 橋面板厚讀取失敗：{error}')
            return ''
        for problem in found['problems']:
            self.log(f'橋梁總表：{name or inventory} 橋面板厚：{problem}')
        self.store_span_table(inventory, found.get('structures') or [])
        values = set(found['spans'].values())
        if len(values) > 1:
            self.log(f"橋梁總表：{name or inventory} 各孔橋面板厚不同（" +
                     '、'.join(f'{k}={v}' for k, v in found['spans'].items()) + f"），總表填最多孔的 {found['value']} m")
        elif not found['value']:
            self.log(f'橋梁總表：{name or inventory} 網站橋面板明細沒有厚度，橋面板厚不填')
        return found['value']

    def read_scan(self, date, bridge, kind):
        path = self.scan_dir / self.safe_name(f'{date}-{bridge}-{kind}.json')
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    def show_list_report(self, report, ask):
        self.refresh_list_status()
        for line in report:
            self.log(f'橋梁總表：{line}')
        self.statusBar().showMessage('橋梁總表已同步：' + report[0], 10000)
        if ask:
            QMessageBox.information(self, '橋梁總表', '已同步：\n' + '\n'.join(f'・{line}' for line in report[:25]))

