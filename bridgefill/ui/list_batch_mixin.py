"""⑥ 橋梁總表批次作業：只整理前期、重新建檔、依總表歸類、已拆除警告、手動配對與批次同步 Mixin。"""
import shutil
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QGridLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..core import bridge_list, list_template, store_organize
from ..core.google_sync import GoogleSyncError
from ..core.local_files import APP_DIR, BACKUP_DIR
from ..core.matching import defects_from_scan
from ..core.review import saved_sessions
from ..core.scheduler import load_list_bridges
from ..core.storage import discover_completed_outputs, read_completed_output, sources_from_completed
from ..site.pages import comment_list_url, group_bridges, parse_comment_list, parse_history, previous_inspection
from ..site.scan import Stopped
from ..site.session import LOGIN_URL
from .fetcher import FetchError, SessionExpiredError
from .progress_ui import run_with_progress
from .review_card import WheelSafeCombo
from .ui_constants import BridgeChoice, LIST_CHECKPOINT, PRIOR_FOLDER, changed_rows, history_text, roc_year_of, run_bg


def format_batch_duration(seconds):
    """將秒數格式化為易讀中文耗時／預估剩餘時間（例：45 秒、3 分 20 秒、1 小時 12 分）。"""
    sec = max(int(round(seconds or 0)), 0)
    if sec < 60:
        return f'{sec} 秒'
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f'{mins} 分 {rem} 秒' if rem else f'{mins} 分'
    hours, mins = divmod(mins, 60)
    return f'{hours} 小時 {mins} 分' if mins else f'{hours} 小時'


class ListBatchMixin:
    def _on_list_batch_action_clicked(self):
        state = getattr(self, '_batch_state', None)
        if isinstance(state, dict) and state.get('active'):
            self.stop()
        elif hasattr(self, 'list_batch_frame'):
            self.list_batch_frame.hide()

    def _begin_batch_progress(self, title, total):
        total = max(int(total or 0), 0)
        self._batch_state = {
            'title': str(title or '批次作業'),
            'total': total,
            'started': time.monotonic(),
            'current_bridge': '',
            'active': True,
            'done': 0,
            'failed': 0,
            'completed': 0,
        }
        if hasattr(self, 'list_batch_frame'):
            self.list_batch_frame.setStyleSheet('QFrame{background:#eff6ff; border:1px solid #93c5fd; border-radius:6px;}')
            self.list_batch_title.setStyleSheet('font-weight:bold; color:#1e3a8a; font-size:9.6pt; border:none;')
            self.list_batch_title.setText(f'{title}（共 {total} 座，準備開始…）')
            self.list_batch_bar.setRange(0, max(total, 1))
            self.list_batch_bar.setValue(0)
            self.list_batch_meta.setText('已完成 0 座｜失敗／待配對 0 座｜計算預估時間中…')
            self.list_batch_detail.setText('準備中…')
            self.list_batch_stop_btn.setText('⏹ 停止')
            self.list_batch_stop_btn.setEnabled(True)
            self.list_batch_frame.show()
        if hasattr(self, 'batch_bar') and hasattr(self, 'batch_label'):
            short = str(title or '批次作業').split('（', 1)[0]
            self.batch_label.setText(f'{short} 0/{total}')
            self.batch_bar.setRange(0, max(total, 1))
            self.batch_bar.setValue(0)
            self.batch_label.show()
            self.batch_bar.show()
        app = QApplication.instance()
        if app is not None:
            app.processEvents()

    def _update_batch_progress(self, current_index, total, bridge='', done=0, failed=0, detail='', completed=None):
        st = getattr(self, '_batch_state', None)
        if not isinstance(st, dict):
            return
        total = max(int(total or st.get('total') or 0), 0)
        done = int(done or 0)
        failed = int(failed or 0)
        comp = int(completed if completed is not None else max(current_index - 1, 0))
        comp = max(0, min(comp, total))
        st.update(total=total, done=done, failed=failed, completed=comp)
        if bridge:
            st['current_bridge'] = str(bridge)
        elapsed = max(time.monotonic() - st.get('started', time.monotonic()), 0.0)
        pct = (comp / total * 100.0) if total else 0.0
        if comp >= 1 and comp < total:
            eta = (elapsed / comp) * (total - comp)
            time_part = f'已耗時 {format_batch_duration(elapsed)}｜預估剩餘約 {format_batch_duration(eta)}'
        elif comp >= total and total > 0:
            time_part = f'總耗時 {format_batch_duration(elapsed)}'
        elif elapsed >= 2.0:
            time_part = f'已耗時 {format_batch_duration(elapsed)}｜計算預估時間中…'
        else:
            time_part = '計算預估時間中…'
        title = st.get('title', '批次作業')
        if hasattr(self, 'list_batch_frame'):
            idx_show = min(max(int(current_index or 1), 1), max(total, 1))
            self.list_batch_title.setText(f'{title}　第 {idx_show}／{total} 座（{pct:.1f}%）')
            self.list_batch_bar.setRange(0, max(total, 1))
            self.list_batch_bar.setValue(comp)
            self.list_batch_meta.setText(f'已完成 {done} 座｜失敗／待配對 {failed} 座｜{time_part}')
            if detail:
                self.list_batch_detail.setText(detail)
            elif bridge:
                self.list_batch_detail.setText(f'目前處理：{bridge}')
        if hasattr(self, 'batch_bar') and hasattr(self, 'batch_label'):
            short = str(title).split('（', 1)[0]
            self.batch_label.setText(f'{short} {comp}/{total}')
            self.batch_bar.setRange(0, max(total, 1))
            self.batch_bar.setValue(comp)
        app = QApplication.instance()
        if app is not None:
            app.processEvents()

    def _set_batch_substep(self, text):
        st = getattr(self, '_batch_state', None)
        if not isinstance(st, dict) or not st.get('active'):
            return
        if hasattr(self, 'list_batch_detail'):
            bridge = st.get('current_bridge') or ''
            self.list_batch_detail.setText(f'目前處理：{bridge} — {text}' if bridge else str(text))

    def _finish_batch_progress(self, summary, stopped=False):
        st = getattr(self, '_batch_state', None)
        elapsed = 0.0
        total = completed = done = failed = 0
        if isinstance(st, dict):
            st['active'] = False
            elapsed = max(time.monotonic() - st.get('started', time.monotonic()), 0.0)
            total = int(st.get('total', 0))
            completed = int(st.get('completed', 0))
            done = int(st.get('done', 0))
            failed = int(st.get('failed', 0))
        if hasattr(self, 'list_batch_frame'):
            if stopped:
                self.list_batch_frame.setStyleSheet('QFrame{background:#fffbeb; border:1px solid #fcd34d; border-radius:6px;}')
                self.list_batch_title.setStyleSheet('font-weight:bold; color:#92400e; font-size:9.6pt; border:none;')
                self.list_batch_title.setText(f'⚠ {summary}（已停止／暫停）')
                self.list_batch_detail.setText('已保存目前完成的進度，下次再按同一按鈕即可自動接續。')
            else:
                self.list_batch_frame.setStyleSheet('QFrame{background:#f0fdf4; border:1px solid #86efac; border-radius:6px;}')
                self.list_batch_title.setStyleSheet('font-weight:bold; color:#166534; font-size:9.6pt; border:none;')
                self.list_batch_title.setText(f'✓ {summary}')
                self.list_batch_detail.setText('批次作業已結束並存檔。')
            self.list_batch_bar.setRange(0, max(total, 1))
            self.list_batch_bar.setValue(completed)
            self.list_batch_meta.setText(
                f'已完成 {done} 座｜失敗／待配對 {failed} 座｜總耗時 {format_batch_duration(elapsed)}'
            )
            self.list_batch_stop_btn.setText('✕ 隱藏')
            self.list_batch_stop_btn.setEnabled(True)
        if hasattr(self, 'batch_bar') and hasattr(self, 'batch_label'):
            self.batch_label.hide()
            self.batch_bar.hide()

    def sync_prior_only(self):
        """尚無本期的橋：整理「前期觀測劣化」（前期全部缺失）與過去維修紀錄（不動本期新增欄）。"""
        path = self.list_ready(True)
        if path is None:
            return
        name, ok = QInputDialog.getText(self, '只整理前期', '橋名（尚無本期紀錄也可以）：', text=self.bridge_name.text())
        if not ok or not name.strip():
            return
        self.set_busy(True)
        try:
            bridge = self.find_bridge(name.strip())
            if bridge is None:
                return
            report = self.write_prior_only(path, bridge.inventory_id, bridge.name)
        except (FetchError, PermissionError, ValueError, bridge_list.ListError, Stopped) as error:
            self.log(f'橋梁總表同步失敗：{error}')
            QMessageBox.warning(self, '橋梁總表', str(error))
            return
        finally:
            self.set_busy(False)
        self.show_list_report(report, True)

    def prior_only_sources(self, inventory, name):
        """一座橋只整理前期（尚無本期）的資料：前期掃描（已建檔沿用）、維修紀錄、基本資料。錯誤直接丟出。
        有更早的維修紀錄才往前掃描維修前那次檢測；沒有維修紀錄只讀前期。"""
        history = self.history_records(inventory)
        latest = history[0] if history else None
        prior_record = (previous_inspection(history, latest.inspect_id, latest.date)
                        if latest and latest.date.startswith(self.this_year()) else latest)
        if prior_record is None:
            return self.new_bridge_sources(inventory, name, latest)
        name = name or prior_record.bridge
        prior_scan, message = self.cached_scan(prior_record, name)
        self.log(f'橋梁總表：{name} 前期 {prior_record.date}：{message}')
        prior_year = roc_year_of(prior_record.date)
        prior_defects = defects_from_scan(prior_scan, '前期')
        items = bridge_list.prior_items(prior_defects, prior_year, self.rules)
        repairs, triggers = self.repair_sources(inventory, name, history, prior_year)
        header = dict(prior_scan.get('header', {}))
        basic = self.fetch_basic_values(inventory, name, header.get('管理機關', ''))
        sources = bridge_list.Sources(
            str(inventory), header, basic, items, None, [], repairs, [],
            [(prior_year, d) for d in prior_defects], prior_year, triggers,
            bridge_list.heights_value(header.get('檢測員意見')), '', bridge_list.railing_height(prior_scan))
        sources.uninspected = bridge_list.uninspected_lines(prior_scan, prior_year)
        for line in sources.uninspected:
            self.log(f'橋梁總表：{name} 前期提醒：{line}（寫入前期觀測劣化 U=2，紅色粗體）')
        self.add_report_data(sources, name, prior_year)
        if sources.new_items is not None:              # 前期建檔（尚無本期）不寫入六張基本照片欄，免多餘查詢
            sources.photos_done = self.photos_uploaded(inventory, basic, f'{self.this_year()}-01-01', header.get('管理機關', ''))
        sources.deck = self.read_deck(inventory, name)
        return sources

    def new_bridge_sources(self, inventory, name, latest):
        """沒有前期檢測紀錄（新建橋梁）：前期觀測劣化寫「本橋為新建橋梁，未有前期資料」，基本資料照常核對
        。latest：本年度紀錄（有的話）。"""
        basic = self.fetch_basic_values(inventory, name, latest.agency if latest else '')
        header = {'橋梁名稱': name or (latest.bridge if latest else ''), '橋梁編號': latest.code if latest else '',
                  '管理機關': latest.agency if latest else ''}
        sources = bridge_list.Sources(str(inventory), header, basic, new_bridge=True)
        self.log(f"橋梁總表：{header['橋梁名稱']} 沒有前期檢測紀錄，前期觀測劣化寫「{bridge_list.NEW_BRIDGE_TEXT}」")
        self.add_report_data(sources, header['橋梁名稱'], None)
        if sources.new_items is not None:
            sources.photos_done = self.photos_uploaded(inventory, basic, f'{self.this_year()}-01-01', header['管理機關'])
        sources.deck = self.read_deck(inventory, header['橋梁名稱'])
        return sources

    def basic_only_sources(self, inventory, name):
        """只比對 ID 與基本資料：讀基本資料頁（一頁，唯讀），核對系統資料欄位並從歷年意見補前期淨高。"""
        basic = self.fetch_basic_values(inventory, name)
        sources = bridge_list.Sources(str(inventory), {'橋梁名稱': basic.get('bridge_name', '') or name}, basic,
                                      only_basic=True)
        sources.deck = self.read_deck(inventory, name)
        sources.prior_height = self.prior_height_from_comments(inventory, name)
        return sources

    def prior_height_from_comments(self, inventory, name=''):
        """基本資料 →「歷年檢測員意見」（一頁，唯讀）：前期那次的意見中的橋下淨高（最新一筆是本年度時取前一筆）。
        讀不到回傳空白，不影響其他欄位；登入逾時或手動停止立即往上拋出。"""
        try:
            rows = parse_comment_list(self.fetcher.get(comment_list_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'橋梁總表：{name or inventory} 歷年檢測員意見讀取失敗：{error}')
            return ''
        if rows and rows[0]['date'].startswith(self.this_year()):
            rows = rows[1:]                              # 本年度那筆是本期，不是前期
        if not rows:
            return ''
        height = bridge_list.heights_value(rows[0]['opinion'])
        if height:
            self.log(f"橋梁總表：{name or inventory} 前期 {rows[0]['date']} 檢測員意見淨高：{height.replace(chr(10), '、')}")
        else:
            self.log(f"橋梁總表：{name or inventory} 前期 {rows[0]['date']} 檢測員意見沒有寫淨高，前期梁下淨高不填")
        return height

    def write_prior_only(self, path, inventory, name):
        return bridge_list.write(path, self.prior_only_sources(inventory, name), BACKUP_DIR)

    def list_rows(self, book, sheet_name):
        """總表某工作表的橋：[(二代系統ID, 橋名, 已整理)]（沒有 ID 的用橋名查詢；已整理＝序號綠色）。"""
        sheet = book[sheet_name]
        heads = {bridge_list.key(c.value): c.column for c in sheet[1] if c.value}
        id_col, name_col = heads.get(bridge_list.key('二代系統ID')), heads.get(bridge_list.key('橋梁名稱'))
        rows = []
        for row in range(2, sheet.max_row + 1):
            name = str(sheet.cell(row, name_col).value or '').strip() if name_col else ''
            value = sheet.cell(row, id_col).value if id_col else None
            ident = str(int(value)) if isinstance(value, (int, float)) else str(value or '').strip()
            if name or ident:
                rows.append((ident, name, bridge_list.serial_done(sheet, row, heads)))
        return rows

    def batch_prior_only(self, sheet_name=None, ask=True, restart=False):
        """批次整理前期：總表某工作表的每座橋只整理前期。序號已是綠色（整理過）的跳過，可中斷後接續。"""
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
            sheet_name, ok = QInputDialog.getItem(self, '建立前期劣化資料', '處理哪個工作表：',
                                                  ['（全部工作表）'] + [n for n in book.sheetnames
                                                                     if n != list_template.GUIDE_SHEET], 0, False)
            if not ok:
                return {}
        every = sheet_name == '（全部工作表）'
        names = [n for n in book.sheetnames if n != list_template.GUIDE_SHEET] if every else [sheet_name]
        rows = [r for name in names for r in self.list_rows(book, name)]
        done = sum(1 for *_, finished in rows if finished)
        if ask:
            box = QMessageBox(self)
            box.setWindowTitle('建立前期劣化資料')
            box.setText(f'「{sheet_name}」共 {len(rows)} 座橋，序號綠色（已整理）{done} 座。\n'
                        '逐座讀取前期、維修紀錄與基本資料（唯讀）後寫入總表，每 10 座存檔一次；'
                        '完成的序號標綠色、未完成標黃色，中斷後再按一次會從未完成的接續。\n'
                        '第一次每座約 1～2 分鐘，已建檔的會沿用。期間請勿開啟總表檔。')
            if done >= len(rows):                       # 防呆：已全部建檔
                box.setText(f'「{sheet_name}」{len(rows)} 座的前期劣化資料都已建檔（序號綠色，此步驟已完成）。\n'
                            '要全部重新建檔嗎？（會重新整理前期觀測劣化、維修紀錄並核對基本資料）')
                go = None
            else:
                go = box.addButton(f'接續（{len(rows) - done} 座）', QMessageBox.ButtonRole.AcceptRole)
            again = box.addButton(f'全部重新（{len(rows)} 座）', QMessageBox.ButtonRole.DestructiveRole)
            box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is None or box.clickedButton() not in (go, again):
                return {}
            restart = box.clickedButton() is again
        jobs = [(ident, name) for ident, name, finished in rows if restart or not finished]
        results = self.run_list_batch(jobs, f'建立前期劣化資料（{sheet_name}）', ask, path, book, None if every else sheet_name)
        self.refresh_list_status()
        return results

    def rebuild_prior(self, inventory=None, ask=True):
        """重新建立單座橋的前期劣化資料（二代系統ID 填錯更正後）：
        輸入（更正後的）二代系統ID → 總表找到該列 → 清掉程式整理的資料、舊的前期掃描檔移到 backup →
        重新讀取基本資料與前期資料並建檔。回傳 {橋名: 結果}。"""
        path = self.list_ready(ask)
        if path is None or self.busy:
            return {}
        if inventory is None:
            inventory, ok = QInputDialog.getText(
                self, '重新建立前期劣化資料',
                '輸入要重新建立的橋的二代系統ID（請先在總表把錯的 ID 改成正確的，存檔並關閉 Excel）：')
            if not ok:
                return {}
        inventory = str(inventory).strip()
        try:
            book = bridge_list.open_book(path)
        except bridge_list.ListError as error:
            if ask:
                QMessageBox.warning(self, '重新建立前期劣化資料', str(error))
            return {}
        sheet, row, name = bridge_list.clear_row(book, inventory)
        if sheet is None:
            message = f'總表中找不到二代系統ID「{inventory}」，請先在總表填入正確的 ID 後存檔關閉，再重新操作。'
            self.log(f'重新建立前期劣化資料：{message}')
            if ask:
                QMessageBox.information(self, '重新建立前期劣化資料', message)
            return {}
        if ask and QMessageBox.question(
                self, '重新建立前期劣化資料',
                f'找到：{sheet.title} 第 {row} 列「{name}」（ID {inventory}）。\n\n'
                '會清掉這一列程式整理的資料（前期／本期劣化、維修紀錄、淨高、基本資料核對等；ID、橋名、下橋路徑與輔助設備保留），'
                '舊的前期掃描檔移到 backup，重新讀取基本資料與前期資料後建檔。要繼續嗎？') != QMessageBox.StandardButton.Yes:
            return {}
        moved = self.retire_prior_files(name)
        self.log(f'重新建立前期劣化資料：{sheet.title} {name}（ID {inventory}）已清除舊資料'
                 + (f'，舊前期掃描檔 {moved} 個移到 backup' if moved else ''))
        results = self.run_list_batch([(inventory, name)], f'重新建立前期劣化資料（{name}）', ask, path, book, sheet.title)
        self.refresh_list_status()
        return results

    def organize_store(self, ask=True, catalog=None):
        """依總表歸類前期與基本資料（舊版的前期掃描檔沒有依縣市政府、工作表歸類）。
        讀總表（本機 Excel 或 Google 試算表）每座橋的工作表、橋名、ID，把 temp\\scan 與 scan 中位置不對的檔案搬到
        scan\\縣市政府\\pre-brigdedata（前期）、pre-brigdeFEdata（基本資料）\\工作表。catalog：測試用。回傳 (搬移數, 說明)。"""
        from ..core import store_organize
        if self.busy:
            return 0, []
        if catalog is None:
            use_cloud = self.list_is_google()
            client = self.google_client() if use_cloud else None
            path = None if use_cloud else self.list_path()
            if (use_cloud and client is None) or (not use_cloud and not (path and Path(path).is_file())):
                if ask:
                    QMessageBox.information(self, '依總表歸類', '請先到「⑥ 同步到橋梁總表」選擇總表檔（或設定 Google 試算表）。')
                return 0, []
            try:
                catalog = run_with_progress(
                    self, '讀取橋梁總表', '正在讀取橋梁總表以規劃前期／基本資料歸類…',
                    load_list_bridges, local_path=None if use_cloud else path, google_client=client,
                    detail='Google 試算表約需數秒，完成後將顯示歸類預覽',
                )
            except Exception as error:
                if ask:
                    QMessageBox.warning(self, '依總表歸類', f'無法讀取橋梁總表：{error}')
                return 0, []
        moves, notes = store_organize.plan(
            catalog.get('bridges') or [], self.store_dir, self.scan_dir, self.login_agency, review_dir=self.review_dir,
            book=self.list_book_name(),
        )
        if not moves:
            text = '前期、基本資料與本期暫存檔都已依總表縣市／鄉鎮市歸類，不需搬移。' + ('\n\n' + '\n'.join(notes[:15]) if notes else '')
            if ask:
                QMessageBox.information(self, '依總表歸類', text)
            self.log('依總表歸類：' + text.replace('\n', ' '))
            return 0, notes

        def _rel_label(target_path):
            for base in (self.store_dir.parent, self.store_dir, self.temp_dir):
                try:
                    return str(target_path.parent.relative_to(base))
                except ValueError:
                    continue
            return str(target_path.parent)

        sample = '\n'.join(f'・{s.name} → {_rel_label(t)}' for s, t in moves[:12])
        if ask and QMessageBox.question(
                self, '依總表歸類',
                f'找到 {len(moves)} 個檔案要依縣市政府／總表名稱／表中鄉鎮市（帶數字）歸類至 scan\\ 與 temp\\：\n'
                f'{sample}' + ('\n…' if len(moves) > 12 else '') + '\n\n要搬移嗎？（只搬移檔案，內容不變）') \
                != QMessageBox.StandardButton.Yes:
            return 0, notes
        moved, more = store_organize.apply(moves)
        if moved:
            try:
                from ..core.scan_index import get_scan_index
                get_scan_index((self.store_dir, self.scan_dir, getattr(self, 'temp_dir', None))).invalidate()
            except Exception:
                pass
        notes += more
        summary = f'依總表歸類：已搬移 {moved}／{len(moves)} 個檔案' + (f'；{len(notes)} 個未搬移' if notes else '')
        self.log(summary + ('：' + '；'.join(notes) if notes else ''))
        if ask:
            QMessageBox.information(self, '依總表歸類', summary + ('\n\n' + '\n'.join(notes[:15]) if notes else ''))
        return moved, notes

    def prompt_unorganized_store(self, force=False):
        """啟動自動偵測提醒：發現舊版尚未依『縣市政府／表中鄉鎮市』歸類的前期或暫存檔時，柔和提示一鍵依總表歸類。"""
        if self.busy:
            return False
        if not force:
            if not self.isVisible():
                return False
            if self.layout_ratios().get('suppress_organize_prompt'):
                return False
        unorganized = run_bg(
            store_organize.find_unorganized_files,
            self.store_dir, self.scan_dir, review_dir=self.review_dir, book=self.list_book_name(),
        )
        if not unorganized:
            return False
        has_list = (self.list_is_google() and self.google_client() is not None) or \
            (not self.list_is_google() and self.list_path() is not None and self.list_path().is_file())
        if not has_list:
            self.log(
                f'偵測到 {len(unorganized)} 筆舊版前期／暫存資料尚未依鄉鎮市歸類；'
                '於「⑥ 橋梁總表」設定好總表後，可至「其他功能 → 年度總表初始化與前期建檔 → 依總表歸類前期與基本資料…」一鍵整理'
            )
            return False
        preview = '\n'.join(f'・{p.name}' for p in unorganized[:8])
        if len(unorganized) > 8:
            preview += f'\n…等共 {len(unorganized)} 個檔案'
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle('偵測到舊版前期／暫存資料')
        box.setText(
            f'偵測到 {len(unorganized)} 個舊版掃描或前期資料尚未依「縣市政府／表中鄉鎮市（帶入數字）」歸類：\n\n'
            f'{preview}\n\n'
            '是否立即依目前設定的橋梁總表一鍵歸類至新版資料夾？\n'
            '（歸類前會再次顯示清單供確認，只搬移檔案、不修改內容；不歸類仍可照常沿用）'
        )
        btn_now = box.addButton('立即依總表歸類', QMessageBox.ButtonRole.AcceptRole)
        btn_later = box.addButton('稍後再說', QMessageBox.ButtonRole.RejectRole)
        btn_never = box.addButton('不再提醒', QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(btn_now)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_now:
            self.organize_store(ask=True)
            return True
        if clicked is btn_never:
            self.remember_setting('suppress_organize_prompt', True)
            self.log('已關閉舊版前期資料啟動歸類提醒（隨時仍可從「其他功能 → 年度總表初始化與前期建檔 → 依總表歸類前期與基本資料…」手動執行）')
        return False

    def retire_prior_files(self, bridge):
        """這座橋的前期掃描檔（存放資料夾與舊位置）移到 backup，讓重新建檔時重新掃描。回傳移動的檔數。"""
        files = self.prior_files(bridge) if bridge else []
        if not files:
            return 0
        target = self.store_dir.parent / 'backup' / f'前期重建-{datetime.now():%Y%m%d-%H%M%S}'
        target.mkdir(parents=True, exist_ok=True)
        moved = 0
        for path in files:
            try:
                shutil.move(str(path), str(target / path.name))
                moved += 1
                try:
                    from ..core.scan_index import get_scan_index
                    get_scan_index((self.store_dir, self.scan_dir)).drop_file(path)
                except Exception:
                    pass
            except OSError as error:
                self.log(f'舊前期掃描檔無法移動：{path.name}：{error}')
        return moved

    def run_list_batch(self, jobs, title, ask, path, book=None, only=None, basic=False):
        """依序處理 [(ID 或空白, 橋名)]：只整理前期（basic=True：只比對 ID 與基本資料），寫入已開啟的總表，
        每 10 座存檔一次（開始前先備份）；沒有 ID 的查到唯一一座就把 ID 寫回總表。前期建檔完成的序號標綠、失敗標黃。
        單座失敗不影響其他座；停止或檔案被鎖住時先存檔再結束。回傳 {橋名: 結果}。"""
        results = {}
        try:
            book = book or bridge_list.open_book(path)
            bridge_list.save_book(book, path, BACKUP_DIR)       # 開始前備份並確認檔案可寫入
        except bridge_list.ListError as error:
            self.log(f'{title}：{error}')
            if ask:
                QMessageBox.warning(self, '橋梁總表', str(error))
            return results
        self.stop_requested = False
        pending, unmatched, demolished = 0, [], []
        done_count = failed_count = processed_count = 0
        session_expired = False
        if jobs:
            self._begin_batch_progress(title, len(jobs))
        aborted = False
        try:
            for number, (ident, name) in enumerate(jobs, 1):
                if self.stop_requested:
                    results[name or ident] = '已停止'
                    continue
                label = name or ident
                self.statusBar().showMessage(f'{title} {number}／{len(jobs)}：{label}')
                self._update_batch_progress(
                    number, len(jobs), bridge=label, done=done_count, failed=failed_count,
                    detail=f'目前處理：{label}（讀取網站資料中…）', completed=processed_count,
                )
                self.set_busy(True)
                located = bridge_list.find_row(book, ident, '', name, only)[0]
                self.list_sheet = only or (located.title if located is not None else '')   # 存放資料夾依工作表分開
                self._sheet_book = None
                try:
                    if not ident:
                        found = self.find_bridge(name, unattended=True)
                        self.store_folder(PRIOR_FOLDER, found.agency or found.place)        # 記下縣市（存放資料夾）
                        bridge_list.set_inventory_id(book, name, found.inventory_id, only)
                        ident = found.inventory_id
                    sources = self.list_sources(ident, name, basic)
                    report = bridge_list.write_row(book, sources, only)
                    results[label] = '完成'
                    done_count += 1
                    for line in report:
                        self.log(f'橋梁總表：{line}')
                    self.note_demolished(demolished, book, ident, name, sources, only)
                except SessionExpiredError as error:
                    session_expired = True
                    self.log(f'{title}：BMS2 登入已逾時，已暫停於第 {number}／{len(jobs)} 座（已處理進度立即存檔，不將剩餘橋梁標記失敗）')
                    if hasattr(self, 'show_site'):
                        self.show_site(True)
                    if hasattr(self, 'view'):
                        self.view.open(LOGIN_URL)
                    self.stop_requested = True
                    break
                except BridgeChoice as error:                       # 多座同名／查無且沒有 ID：批次結束後手動配對
                    results[label] = f'待配對：{error}'
                    failed_count += 1
                    unmatched.append((name, error.bridges))
                    self.log(f'{title}：{name}：{error}')
                    bridge_list.mark_failed(book, ident, name, only)
                except (FetchError, PermissionError, ValueError, bridge_list.ListError, Stopped) as error:
                    results[label] = f'失敗：{error}'
                    failed_count += 1
                    self.log(f'{title}：{label}：{error}')
                    bridge_list.mark_failed(book, ident, name, only)
                except Exception as error:                          # 防單座未預期程式例外中斷整批建檔
                    results[label] = f'失敗（程式異常）：{error}'
                    failed_count += 1
                    self.log(f'{title}：{label} 處理異常（已略過並繼續下一座）：{type(error).__name__}: {error}')
                    try:
                        bridge_list.mark_failed(book, ident, name, only)
                    except Exception:
                        pass
                finally:
                    self.set_busy(False)
                processed_count += 1
                pending += 1
                save_note = ''
                if pending >= LIST_CHECKPOINT:                    # 斷點：每 10 座存檔一次
                    try:
                        bridge_list.save_book(book, path)
                        self.log(f'{title}：已存檔（{number}／{len(jobs)}）')
                        save_note = f'（已自動存檔斷點 {number}／{len(jobs)}）'
                        pending = 0
                    except bridge_list.ListError as error:
                        self.log(f'{title}：{error}，已停止')
                        self.stop_requested = True
                self._update_batch_progress(
                    number, len(jobs), bridge=label, done=done_count, failed=failed_count,
                    detail=f'剛完成：{label}（{results.get(label, "")}）{save_note}', completed=processed_count,
                )
        except Exception:
            aborted = True
            raise
        finally:
            self.list_sheet = ''
            self._sheet_book = None
            if aborted and jobs:
                try:
                    bridge_list.save_book(book, path)
                except Exception:
                    pass
                self._finish_batch_progress(f'{title}：異常中斷（已處理 {processed_count}／{len(jobs)} 座）', stopped=True)
        self.list_sheet = only or ''
        self._sheet_book = None
        if unmatched and ask and not self.stop_requested:
            results.update(self.match_by_hand(unmatched, book, only, title, basic))
        self.list_sheet = ''
        self._sheet_book = None
        try:
            bridge_list.save_book(book, path)
        except bridge_list.ListError as error:
            self.log(f'{title}：最後存檔失敗：{error}（本次結果未寫入，請關閉總表後重新執行）')
        done = sum(v == '完成' for v in results.values())
        failed_total = sum(v != '完成' and v != '已停止' for v in results.values())
        if isinstance(getattr(self, '_batch_state', None), dict):
            self._batch_state['done'] = done
            self._batch_state['failed'] = failed_total
            self._batch_state['completed'] = max(processed_count, done)
        summary = f'{title}：完成 {done}／{len(jobs)} 座'
        if jobs:
            self._finish_batch_progress(summary, stopped=bool(self.stop_requested or session_expired))
        self.log(summary + '；' + '、'.join(f'{k}：{v}' for k, v in results.items() if v != '完成'))
        self.statusBar().showMessage(summary, 10000)
        if ask:
            if session_expired:
                QMessageBox.warning(
                    self, '網站登入已逾時（已保存進度）',
                    f'{summary}\n\nBMS2 網站登入已逾時，已自動存檔目前完成的進度（剩餘橋梁未標記失敗）。\n'
                    '請在左側重新登入後，再次按同一按鈕即可自動從未完成的橋梁接續執行。',
                )
            else:
                failed = [f'・{k}：{v}' for k, v in results.items() if v != '完成']
                QMessageBox.information(self, '橋梁總表', summary + ('\n\n未完成（序號已標黃色，下次接續）：\n' + '\n'.join(failed[:20])
                                                                if failed else ''))
        if demolished:
            self.log(f'{title}：系統標示「已拆除」的橋 {len(demolished)} 座：' +
                     '、'.join(f"{d['sheet']} {d['name']}（ID {d['id']}，系統名稱 {d['site']}）" for d in demolished))
            if ask and not self.stop_requested:
                results.update(self.review_demolished(demolished, path, title, basic))
        return results

    def note_demolished(self, demolished, book, ident, name, sources, only):
        """系統橋名或總表橋名有「已拆除」：記下這座橋所在的工作表、列與當時的 ID、橋名（批次結束後警告並檢核）。"""
        site = str(sources.basic.get('bridge_name') or sources.header.get('橋梁名稱') or '')
        if '已拆除' not in site + str(name or ''):
            return
        sheet, row, _ = bridge_list.find_row(book, ident, '', name, only)
        if sheet is not None:
            demolished.append({'sheet': sheet.title, 'row': row, 'id': str(ident), 'name': name, 'site': site})

    def review_demolished(self, demolished, path, title, basic=False):
        """已拆除警告：列出系統標示已拆除的橋，請使用者在總表確認、修正（例：更正二代系統ID、
        改填新橋、序號註記「解除管養」）後存檔關閉；按「重新掃描異動」只重新整理 ID 或橋名有改過的橋。回傳 {橋名: 結果}。"""
        lines = '\n'.join(f"・{d['sheet']} 第 {d['row']} 列：{d['name']}（ID {d['id']}；系統名稱：{d['site']}）" for d in demolished)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('已拆除的橋梁')
        box.setText(f'以下 {len(demolished)} 座橋在系統中標示為「已拆除」，可能是二代系統ID 填錯或已改建新橋：\n\n{lines}\n\n'
                    '請用 Excel 開啟總表確認並修正（更正「二代系統ID」、橋名，或在序號註記「解除管養」），'
                    '存檔並關閉 Excel 後按「重新掃描異動」：只重新整理 ID 或橋名有改過的橋。')
        again = box.addButton('重新掃描異動', QMessageBox.ButtonRole.AcceptRole)
        box.addButton('不用，維持現狀', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not again:
            return {}
        try:
            book = bridge_list.open_book(path)
        except bridge_list.ListError as error:
            QMessageBox.warning(self, '橋梁總表', str(error))
            return {}
        jobs, skipped = changed_rows(book, demolished)
        for line in skipped:
            self.log(f'{title}：已拆除檢核：{line}')
        if not jobs:
            QMessageBox.information(self, '已拆除的橋梁', '總表中這些橋的二代系統ID 與橋名都沒有改變，未重新掃描。')
            return {}
        results = {}
        for sheet, ident, name in jobs:
            self.log(f'{title}：已拆除檢核：{sheet} {name} 已修正（ID {ident or "空白"}），重新掃描')
            results.update(self.run_list_batch([(ident, name)], f'{title}（已拆除檢核）', False, path, None, sheet, basic))
        QMessageBox.information(self, '已拆除的橋梁', '重新掃描完成：\n' +
                                '\n'.join(f'・{k}：{v}' for k, v in results.items()))
        return results

    def match_by_hand(self, unmatched, book, only, title, basic=False):
        """手動配對：沒有 ID 且橋名查到多座（或查無）的橋，逐座選擇正確的橋（可重新查詢其他關鍵字），
        選定後把二代系統ID 寫進總表並整理。回傳 {橋名: 結果}。"""
        chosen = self.choose_matches(unmatched)
        results = {}
        for name, bridge in chosen.items():
            if bridge is None:
                results[name] = '待配對：略過'
                continue
            self.set_busy(True)
            try:
                bridge_list.set_inventory_id(book, name, bridge.inventory_id, only)
                report = bridge_list.write_row(book, self.list_sources(bridge.inventory_id, name, basic), only)
                results[name] = '完成'
                self.log(f'{title}：手動配對 {name} → {bridge.name}（ID {bridge.inventory_id}）')
                for line in report:
                    self.log(f'橋梁總表：{line}')
            except (FetchError, PermissionError, ValueError, bridge_list.ListError, Stopped) as error:
                results[name] = f'失敗：{error}'
                self.log(f'{title}：手動配對 {name}：{error}')
            finally:
                self.set_busy(False)
        return results

    def choose_matches(self, unmatched):
        """手動配對視窗：每座一列（總表橋名｜候選橋下拉｜重新查詢…）。回傳 {總表橋名: BridgeMatch 或 None（略過）}。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('手動配對橋梁')
        grid = QGridLayout()
        grid.addWidget(QLabel('總表橋名'), 0, 0)
        grid.addWidget(QLabel('選擇網站上的橋（橋名｜二代系統ID｜管理機關｜所在地｜最新檢測）'), 0, 1)
        combos = {}

        def fill(combo, bridges):
            combo.clear()
            combo.addItem('（略過，不配對）', None)
            for bridge in bridges:
                latest = bridge.latest.date if bridge.latest else '—'
                combo.addItem(f'{bridge.name}｜{bridge.inventory_id}｜{bridge.agency}｜{bridge.place}｜{latest}', bridge)
            combo.setCurrentIndex(1 if len(bridges) == 1 else 0)

        def research(name, combo):
            word, ok = QInputDialog.getText(dialog, '重新查詢', f'「{name}」改用哪個關鍵字查詢（例：部分橋名）：', text=name)
            if not ok or not word.strip():
                return
            try:
                fill(combo, group_bridges(parse_history(self.fetcher.search(word.strip()))))
            except (FetchError, PermissionError, ValueError) as error:
                QMessageBox.warning(dialog, '重新查詢', str(error))
        for row, (name, bridges) in enumerate(unmatched, 1):
            combo = WheelSafeCombo()
            combo.setMinimumContentsLength(40)
            fill(combo, bridges)
            again = QPushButton('重新查詢…')
            again.clicked.connect(lambda _=False, n=name, c=combo: research(n, c))
            grid.addWidget(QLabel(name + ('' if bridges else '（查無）')), row, 0)
            grid.addWidget(combo, row, 1)
            grid.addWidget(again, row, 2)
            combos[name] = combo
        holder = QWidget()
        holder.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(holder)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('配對並整理')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f'下列 {len(unmatched)} 座在總表沒有二代系統ID，橋名查到多座相似的橋（或查無），請選擇正確的橋。\n'
                                '選定後會把二代系統ID 寫進總表（下次就不用再選），並整理前期。'))
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)
        dialog.resize(900, 420)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return {}
        return {name: combo.currentData() for name, combo in combos.items()}

    def batch_sync_sessions(self, items=None, ask=True):
        """批次同步已掃描的橋：本機 Excel 逐座開啟並同步；Google 試算表模式改為讀取 now-output\\*-完成.json 離線批次同步。"""
        if self.list_is_google():
            return self.batch_sync_completed_to_google(items=items, ask=ask)
        path = self.list_ready(ask)
        if path is None:
            return {}
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        if items is None:
            items = self.choose_sessions(sessions, '批次同步已掃描的橋', '勾選要同步到橋梁總表的橋：')
            if not items:
                return {}
        opened = next((i['path'] for i in sessions if (i['bridge'], i['date']) == (self.review.bridge, self.review.current_date)),
                      None)
        results = {}
        done_count = failed_count = processed_count = 0
        self.stop_requested = False
        self._begin_batch_progress('批次同步已掃描的橋', len(items))
        for idx, item in enumerate(items, 1):
            if self.stop_requested:
                results[item['bridge']] = '已停止'
                continue
            self._update_batch_progress(
                idx, len(items), bridge=item['bridge'], done=done_count, failed=failed_count,
                detail=f"目前同步：{item['bridge']}", completed=processed_count,
            )
            if not list(Path(item['path']).parent.glob(f"*-{item['bridge']}-前期.json")) and not self.prior_files(item['bridge']):
                results[item['bridge']] = '失敗：找不到前期掃描檔'
                failed_count += 1
                processed_count += 1
                self._update_batch_progress(
                    idx, len(items), bridge=item['bridge'], done=done_count, failed=failed_count,
                    detail=f"略過：{item['bridge']}（找不到前期掃描檔）", completed=processed_count,
                )
                continue
            self.load_saved(item['path'])
            ok = self.sync_bridge_list(ask=False)
            results[item['bridge']] = '完成' if ok else '失敗（見紀錄）'
            if ok:
                done_count += 1
            else:
                failed_count += 1
            processed_count += 1
            self._update_batch_progress(
                idx, len(items), bridge=item['bridge'], done=done_count, failed=failed_count,
                detail=f"剛同步：{item['bridge']}（{results[item['bridge']]}）", completed=processed_count,
            )
        if opened:
            self.load_saved(opened)                    # 回到原本開著的橋
        done = sum(v == '完成' for v in results.values())
        summary = f'批次同步：完成 {done}／{len(items)} 座'
        self._finish_batch_progress(summary, stopped=bool(self.stop_requested))
        self.log(summary + '；' + '、'.join(f'{k}：{v}' for k, v in results.items()))
        if ask:
            QMessageBox.information(self, '橋梁總表', summary)
        return results

    def choose_sessions(self, sessions, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        listing = QListWidget()
        for item in sessions:
            row = QListWidgetItem(history_text(item))
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Unchecked)
            listing.addItem(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        everything = buttons.addButton('全選', QDialogButtonBox.ButtonRole.ActionRole)
        everything.clicked.connect(lambda: [listing.item(i).setCheckState(Qt.CheckState.Checked) for i in range(listing.count())])
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(text))
        layout.addWidget(listing)
        layout.addWidget(buttons)
        dialog.resize(760, 420)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        return [sessions[i] for i in range(listing.count()) if listing.item(i).checkState() == Qt.CheckState.Checked]

    def batch_sync_completed_to_google(self, items=None, ask=True):
        """Google 試算表離線批次同步：讀取 temp\\**\\now-output\\*-完成.json，不需登入 BMS2 即可一次同步多座橋。"""
        client = self.google_client()
        if client is None:
            if ask:
                QMessageBox.information(self, '批次同步完成檔到 Google', '尚未設定 Google 試算表連線，請先按「設定 Google 試算表連線…」。')
            return {}
        if items is None:
            found = discover_completed_outputs(self.temp_dir)
            if not found:
                if ask:
                    QMessageBox.information(
                        self, '批次同步完成檔到 Google',
                        '目前 temp\\...\\now-output 尚無已輸出的「*-完成.json」檔案。\n'
                        '（於 ⑤ 輸出比對 Excel 時會自動產生；也可從「其他功能 → 開啟核對完成檔…」匯入同事交付的完成檔）',
                    )
                return {}
            dlg = QDialog(self)
            dlg.setWindowTitle('批次同步完成檔（now-output）到 Google 試算表')
            listing = QListWidget()
            for it in found:
                label = (f"{it['bridge']}（ID {it['inventory_id'] or '—'}｜{it['township'] or '未分鄉鎮'}｜"
                         f"本期 {it['date'] or '—'}｜輸出於 {it['saved_at'] or '—'}）")
                row = QListWidgetItem(label)
                row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                row.setCheckState(Qt.CheckState.Checked)
                listing.addItem(row)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.button(QDialogButtonBox.StandardButton.Ok).setText('開始批次同步到 Google')
            buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
            all_btn = buttons.addButton('全選', QDialogButtonBox.ButtonRole.ActionRole)
            none_btn = buttons.addButton('全不選', QDialogButtonBox.ButtonRole.ActionRole)
            all_btn.clicked.connect(lambda: [listing.item(i).setCheckState(Qt.CheckState.Checked) for i in range(listing.count())])
            none_btn.clicked.connect(lambda: [listing.item(i).setCheckState(Qt.CheckState.Unchecked) for i in range(listing.count())])
            buttons.accepted.connect(dlg.accept)
            buttons.rejected.connect(dlg.reject)
            lay = QVBoxLayout(dlg)
            lay.addWidget(QLabel(f'共找到 {len(found)} 份核對完成檔（免登入 BMS2，可直接寫入 Google 試算表）：'))
            lay.addWidget(listing, 1)
            lay.addWidget(buttons)
            dlg.resize(680, 420)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return {}
            items = [found[i] for i in range(listing.count()) if listing.item(i).checkState() == Qt.CheckState.Checked]
            if not items:
                return {}

        results = {}
        done_count = failed_count = processed_count = 0
        self.stop_requested = False
        self._begin_batch_progress('批次同步完成檔到 Google', len(items))
        self.set_busy(True)
        try:
            for idx, item in enumerate(items, 1):
                if self.stop_requested:
                    results[item['bridge']] = '已停止'
                    continue
                self.statusBar().showMessage(f"批次同步完成檔到 Google {idx}／{len(items)}：{item['bridge']}")
                self._update_batch_progress(
                    idx, len(items), bridge=item['bridge'], done=done_count, failed=failed_count,
                    detail=f"目前同步：{item['bridge']} → Google 試算表", completed=processed_count,
                )
                try:
                    data = item.get('data') or read_completed_output(item['path'])
                    sources = sources_from_completed(data, current_only=True)
                    report = client.sync_bridge(sources, sheet=item.get('township', ''))
                    results[item['bridge']] = '完成'
                    done_count += 1
                    for line in report:
                        self.log(f'Google 批次同步：{line}')
                except (GoogleSyncError, OSError, ValueError) as error:
                    results[item['bridge']] = f'失敗：{error}'
                    failed_count += 1
                    self.log(f"Google 批次同步失敗（{item['bridge']}）：{error}")
                processed_count += 1
                self._update_batch_progress(
                    idx, len(items), bridge=item['bridge'], done=done_count, failed=failed_count,
                    detail=f"剛同步：{item['bridge']}（{results[item['bridge']]}）", completed=processed_count,
                )
        finally:
            self.set_busy(False)
        cache = self.__dict__.get('_cloud_stats_cache')
        if isinstance(cache, dict):
            cache.pop(client.url, None)
        done = sum(v == '完成' for v in results.values())
        summary = f'Google 批次同步完成檔：完成 {done}／{len(items)} 座'
        self._finish_batch_progress(summary, stopped=bool(self.stop_requested))
        self.log(summary)
        self.statusBar().showMessage(summary, 10000)
        if ask:
            details = '\n'.join(f'・{k}：{v}' for k, v in results.items())
            QMessageBox.information(self, 'Google 批次同步', f'{summary}\n\n{details}')
        return results

    def open_completed_output_dialog(self, path=None):
        """離線檢視／交接 now-output\\*-完成.json（免登入 BMS2 即可複審比對結果、下橋路徑、意見，並一鍵同步到 Google 或本機總表）。"""
        from PySide6.QtWidgets import QFileDialog, QPlainTextEdit
        if not path:
            start = str(self.temp_dir if self.temp_dir.exists() else APP_DIR)
            path, _ = QFileDialog.getOpenFileName(self, '開啟核對完成整合檔（now-output）', start, '完成整合檔 (*-完成.json);;JSON 檔 (*.json)')
            if not path:
                return None
        try:
            data = read_completed_output(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, '開啟核對完成檔', f'無法讀取檔案：{error}')
            return None
        bridge = str(data.get('bridge') or '').strip()
        inv = str(data.get('inventory_id') or '').strip()
        acc = data.get('access') or {}
        comp = data.get('comparison') or []
        custom = (data.get('custom_fields') or {}).get('values') or {}
        lines = [
            f"橋梁名稱：{bridge}（二代系統ID：{inv or '—'}）",
            f"縣市／鄉鎮：{data.get('county') or '—'} ／ {data.get('township') or '—'}",
            f"檢測日期：前期 {data.get('prior_date') or '—'} → 本期 {data.get('current_date') or '—'}",
            f"輸出模式：{data.get('mode') or 'normal'}｜產出時間：{data.get('exported_at') or '—'}",
            f"比對筆數：共 {len(comp)} 筆",
            '',
            '【下橋路徑與輔助設備】',
            f"下橋路徑：{acc.get('access_path') or '（未填）'}",
            f"輔助設備：{acc.get('access_aux') or '（未填）'}",
            f"特殊情形備註：{acc.get('special_note') or '（無）'}",
        ]
        if custom:
            lines.append('')
            lines.append('【自訂欄位】')
            for k, v in custom.items():
                lines.append(f'・{k}：{v}')
        opinion_txt = str(((data.get('header') or {}).get('current') or {}).get('檢測員意見') or '').strip()
        if opinion_txt:
            lines.append('')
            lines.append('【本期檢測員意見】')
            lines.append(opinion_txt)
        lines.append('')
        lines.append('【比對明細預覽】')
        for r in comp[:40]:
            cur = r.get('current') or {}
            pri = r.get('prior') or {}
            lines.append(f"・[{r.get('final_kind') or r.get('auto_kind')}] {r.get('component')} {r.get('code') or ''}："
                         f"{cur.get('remark') or pri.get('remark') or '—'}")
        if len(comp) > 40:
            lines.append(f'…其餘 {len(comp) - 40} 筆')

        dlg = QDialog(self)
        dlg.setWindowTitle(f'核對完成檔離線檢視 — {bridge}')
        view = QPlainTextEdit('\n'.join(lines))
        view.setReadOnly(True)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.button(QDialogButtonBox.StandardButton.Close).setText('關閉')
        sync_btn = btns.addButton('同步此完成檔到總表', QDialogButtonBox.ButtonRole.ActionRole)
        sync_btn.setEnabled(bool(self.google_client()) if self.list_is_google() else bool(self.list_path() and self.list_path().is_file()))

        def do_sync():
            try:
                sources = sources_from_completed(data, current_only=self.list_is_google())
                if self.list_is_google():
                    report = self.google_client().sync_bridge(sources, sheet=str(data.get('township') or ''))
                else:
                    report = bridge_list.write(self.list_path(), sources, BACKUP_DIR)
            except (GoogleSyncError, bridge_list.ListError, OSError, ValueError) as err:
                QMessageBox.warning(dlg, '同步失敗', str(err))
                return
            self.show_list_report(report, True)

        sync_btn.clicked.connect(do_sync)
        btns.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(view, 1)
        lay.addWidget(btns)
        dlg.resize(740, 520)
        dlg.exec()
        return data
