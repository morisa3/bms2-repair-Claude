"""掃描流程、暫存／前期資料存放與審查載入 Mixin（掃描→比對→載入核對）。"""
import json
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from ..core.bridge_photos import government
from ..core.local_files import APP_DIR, BACKUP_DIR
from ..core.matching import match_scans
from ..core.review import Review, county_of, review_path, saved_sessions
from ..core.scheduler import is_demolished, load_list_bridges
from ..core.storage import (
    NOW_DATA_FOLDER, REPAIR_FOLDER, atomic_write_json, check_file_path, match_existing_township_folder,
    resolve_county, resolve_township_folder, scan_bucket, temp_bucket,
)
from ..site.pages import parse_basic_data, parse_history, parse_inspection
from ..site.scan import (
    Stopped, basic_urls, find_prior, history_url, inventory_id, scan_basic, scan_inspection, scan_record,
    validate_prior_scan,
)
from ..site.session import LOGIN_URL
from .fetcher import FetchError, SessionExpiredError
from .ui_constants import BASIC_FOLDER, NO_CURRENT_TIP, PRIOR_FOLDER, TODO, history_text, is_bridge_id, split_names


class ScanPipelineMixin:
    def current_html(self):
        box = {}
        self.view.page().toHtml(lambda html: box.setdefault('html', html))
        if not self.fetcher.wait_until(lambda: 'html' in box, timeout=10000, interval=100):
            raise FetchError('讀取目前頁面逾時')
        return box['html']

    def save_json(self, header, kind, data):
        date = str(header.get('檢測日期') or '').strip() or datetime.now().strftime('%Y-%m-%d')
        bridge = str(header.get('橋梁名稱') or '').strip()
        if kind == '前期':
            folder = self.store_folder(PRIOR_FOLDER, header.get('管理機關', ''), header=header)
            if isinstance(data, dict) and data.get('repair_trigger'):
                folder = folder / REPAIR_FOLDER               # 維修追溯的舊期另放 brigde-repair
            fname = f'{date}-{bridge}-前期.json'
        elif kind == '基本資料':
            values = data.get('values', {}) if isinstance(data, dict) else {}
            merged_head = dict(header)
            if values.get('county') and not merged_head.get('所在縣市'):
                merged_head['所在縣市'] = values.get('county')
            folder = self.store_folder(BASIC_FOLDER, header.get('管理機關') or header.get('所在地') or values.get('county', ''), header=merged_head)
            fname = f'{date}-{bridge}-基本資料.json'
        elif kind in ('檢測', '本期'):
            if isinstance(data, dict) and isinstance(data.get('header'), dict) and self.list_sheet and not data['header'].get('總表鄉鎮'):
                data['header']['總表鄉鎮'] = self.list_sheet
            if isinstance(data, dict) and isinstance(data.get('header'), dict) and ScanPipelineMixin.list_book(self) \
                    and not data['header'].get('總表名稱'):
                data['header']['總表名稱'] = ScanPipelineMixin.list_book(self)
            folder = self.temp_folder(NOW_DATA_FOLDER, header.get('管理機關', ''), header=header)
            fname = f'{date}-{bridge}-本期.json'
        else:
            folder = self.temp_folder(NOW_DATA_FOLDER, header.get('管理機關', ''), header=header)
            fname = f'{date}-{bridge}-{kind}.json'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in fname)
        atomic_write_json(path, data, indent=2, ensure_ascii=False, default=str)
        try:
            from ..core.scan_index import get_scan_index
            get_scan_index((getattr(self, 'store_dir', None), getattr(self, 'scan_dir', None), getattr(self, 'temp_dir', None))).record_file(path)
        except Exception:
            pass
        return path

    def scan_and_match(self):
        """掃描左側網站目前開著的本期檢測缺失主頁面。"""
        if self.busy:
            return
        try:
            html = self.current_html()
        except FetchError as error:
            self.log(str(error))
            return
        self.run_pipeline(html)

    def run_by_name(self, name=None):
        """輸入橋名即完成：查詢 → 確認橋梁 → 本期／前期 → 掃描 → 配對。"""
        name = (name if name is not None else self.bridge_name.text()).strip()
        if self.busy:
            return
        if not name:
            QMessageBox.information(self, '開始', '請先輸入橋名。')
            return
        names = split_names(name)
        if len(names) > 1:                       # 多座橋（以、或逗號分隔）：依序掃描，完成後再逐座審查
            self.run_batch(names)
            return
        saved = [item for item in saved_sessions(self.scan_dir, self.review_dir) if item['bridge'] == name]
        if saved and not is_bridge_id(name):
            answer = self.ask_resume(saved[0])
            if answer is None:
                return
            if answer == 'continue':
                self.resume(saved[0]['path'])
                return
        self.stop_requested = False
        self.set_busy(True)
        if hasattr(self, 'task_banner'):
            self.task_banner.start(f'🔍 正在查詢「{name}」…', on_cancel=self.stop)
        try:
            self.log(f"查詢{'二代系統ID' if is_bridge_id(name) else '橋名'}：{name}")
            bridges = self.bridges_for(name)
            if not bridges:
                raise ValueError(f'查無「{name}」的定期檢測資料，請確認橋名（或二代系統ID）或改用部分名稱')
            bridge = bridges[0] if not self.needs_pick(bridges, name) else self.choose_bridge(name, bridges)
            if bridge is None:
                self.log('已取消')
                return
            by_exact_id = is_bridge_id(name) and not is_demolished(bridge.name)
            if by_exact_id:
                self.log(f'依二代系統ID {name} 直接開始掃描：{bridge.name}（不需再次確認橋名）')
            else:
                self.log(f'橋梁：{bridge.name}（橋梁系統ID {bridge.inventory_id}），請在左側基本資料確認')
        except SessionExpiredError as error:
            self.log(f'網站登入已逾時：{error}')
            self.show_site(True)
            self.view.open(LOGIN_URL)
            QMessageBox.warning(self, '網站登入已逾時', f'{error}\n\n已自動為您開啟登入頁，重新登入後即可再按「開始掃描」。')
            return
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'中斷：{error}')
            QMessageBox.warning(self, '開始', str(error))
            return
        finally:
            if hasattr(self, 'task_banner'):
                self.task_banner.finish()
            self.set_busy(False)
        if by_exact_id:
            self.agency, self.place = bridge.agency or '', bridge.place or ''
            self.process_bridge(bridge)
        else:
            self.ask_bridge(bridge)

    def ask_bridge(self, bridge):
        """左側開啟基本資料，上方黃色提示列請使用者確認後才掃描（可捲動網站核對）。"""
        self.pending_bridge = bridge
        self.agency, self.place = bridge.agency or '', bridge.place or ''
        self.show_site(True)
        self.view.open(basic_urls(bridge.inventory_id)['basic'])
        latest = bridge.latest.date if bridge.latest else '—'
        note = ''
        if latest == '—' or not latest.startswith(self.this_year()):
            note = (f'\n※ 網站上還沒有 {self.this_year()} 年的檢測紀錄：確認後會先把最新一期（{latest}）當作前期掃描建檔，'
                    '再重新讀取歷史紀錄；有本年度紀錄才掃描本期，沒有就先停在這裡。')
        self.confirm_text.setText(f'請確認左側基本資料是否為要處理的橋：{bridge.name}｜橋梁系統ID {bridge.inventory_id}｜'
                                  f'{bridge.agency}｜{bridge.place}｜最新檢測 {latest}' + note)
        self.confirm_bar.show()
        self.start_button.setEnabled(False)

    def confirm_bridge(self, accepted):
        bridge, self.pending_bridge = self.pending_bridge, None
        self.confirm_bar.hide()
        self.start_button.setEnabled(True)
        if bridge is None:
            return
        if not accepted:
            self.log('已取消：不是這座橋')
            return
        self.process_bridge(bridge)

    def sheet_of(self, bridge):
        """這座橋在橋梁總表的工作表（鄉鎮資料夾用）：依二代系統ID 找，沒有 ID 時用橋名（只有一座同名才算）。
        總表沒設定或讀不到回傳空白（改用網站的所在鄉區）。總表目錄快取 10 分鐘，本機 Excel 存檔後重讀。"""
        inventory = str(getattr(bridge, 'inventory_id', '') or '').strip()
        name = str(getattr(bridge, 'name', '') or '').strip()
        try:
            cloud = self.list_is_google()
            client = self.google_client() if cloud else None
            path = None if cloud else self.list_path()
            if (cloud and client is None) or (not cloud and (path is None or not path.is_file())):
                return ''
            key = ('google', client.url) if cloud else ('excel', str(path), path.stat().st_mtime)
            cached = getattr(self, '_sheet_catalog', None)
            if not cached or cached[0] != key or (datetime.now() - cached[1]).total_seconds() > 600:
                catalog = load_list_bridges(local_path=path, google_client=client)
                self._sheet_catalog = cached = (key, datetime.now(), catalog.get('bridges') or [])
        except Exception as error:                         # 總表讀不到不影響掃描，只是改用網站的所在鄉區
            self.log(f'總表讀不到，鄉鎮資料夾改用網站的所在鄉區：{error}')
            return ''
        rows = cached[2]
        by_id = [r for r in rows if inventory and str(r.get('inventory_id') or '').strip() == inventory]
        by_name = [r for r in rows if name and str(r.get('name') or '').strip() == name]
        found = by_id or (by_name if len(by_name) == 1 else [])
        return str(found[0].get('sheet') or '').strip() if found else ''

    def process_bridge(self, bridge, show=True, sheet=None):
        """確認後處理一座橋：歷史紀錄 → 本期（沒有本年度紀錄時先建檔前期）→ 掃描並配對。
        show=False（多橋、排程掃描）：不跳對話框、不載入畫面，只存掃描檔。回傳 'scanned'／'prebuilt'／'failed'。
        sheet：這座橋在總表的工作表（依總表掃描時已知）；None 時依二代系統ID 到總表查，不沿用上一座橋的工作表。"""
        self.list_sheet = sheet if sheet is not None else self.sheet_of(bridge)
        self._sheet_book = None                            # 掃描：總表層用目前同步的總表
        self.stop_requested = False
        self.set_busy(True)
        if hasattr(self, 'task_banner'):
            self.task_banner.start(f'🔍 正在讀取「{bridge.name}」歷史與本期頁面…', on_cancel=self.stop)
        try:
            history = parse_history(self.fetcher.get(history_url(bridge.inventory_id))) or bridge.records
            current = history[0]
            if not current.date.startswith(self.this_year()):
                current = self.prebuild_prior(bridge, history)
                if current is None:
                    self.log(f'仍沒有 {self.this_year()} 年的檢測紀錄：前期已建檔，本期先不掃描')
                    self.summary.setText(NO_CURRENT_TIP.format(bridge=bridge.name, year=self.this_year(), date=history[0].date))
                    if show:
                        QMessageBox.information(self, '前期已建檔', NO_CURRENT_TIP.format(
                            bridge=bridge.name, year=self.this_year(), date=history[0].date))
                    return 'prebuilt'
                self.log(f'已有本年度紀錄 {current.date}，開始掃描本期')
            if not current.edit_url:
                raise ValueError(f'最新一期 {current.date} 沒有「修改」連結，無法讀取（可能不是本公司的檢測）')
            self.log(f'本期：{current.date}（檢測系統ID {current.inspect_id}）')
            html = self.fetcher.get(current.edit_url)
            if show:
                self.view.open(current.edit_url)          # 左側同步顯示本期缺失主頁面
        except SessionExpiredError as error:
            self.log(f'網站登入已逾時：{bridge.name}：{error}')
            if not show:
                raise
            self.show_site(True)
            self.view.open(LOGIN_URL)
            QMessageBox.warning(self, '網站登入已逾時', f'{error}\n\n已自動為您開啟登入頁，重新登入後即可再按「開始掃描」。')
            return 'failed'
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'中斷：{bridge.name}：{error}')
            if show:
                QMessageBox.warning(self, '開始', str(error))
            return 'failed'
        except Stopped as error:
            self.log(str(error))
            return 'failed'
        finally:
            if hasattr(self, 'task_banner'):
                self.task_banner.finish()
            self.set_busy(False)
        return 'scanned' if self.run_pipeline(html, show) else 'failed'

    def resume(self, path):
        """接續之前的掃描：讀掃描檔與審查檔，不重新掃描；左側開回本期缺失主頁面。
        送出期間也可以開啟其他已掃描的橋（送出在背景繼續）。"""
        if self.busy and not self.sending:
            message = ('正在掃描、上傳照片或寫入意見，完成（或按「停止」）後才能開啟其他紀錄；'
                       '「② 送出資料」期間則可以開啟')
            self.statusBar().showMessage(message, 8000)
            self.log(message)
            return
        self.load_saved(path)
        county = county_of(self.current_header)
        if county:
            self.log(f"已開啟：{self.current_header.get('橋梁名稱', '')}（{county}），請確認左側網站登入的是這個縣市的帳號")
        if self.current_main:
            self.view.open(self.current_main)
            self.show_site(True)

    def ask_resume(self, item):
        """同一座橋已有掃描紀錄：接續（不重新掃描）或重新掃描。回傳 'continue'／'rescan'／None。"""
        box = QMessageBox(self)
        box.setWindowTitle('已有掃描紀錄')
        box.setText(f'「{item["bridge"]}」已在 {item["updated"]:%m/%d %H:%M} 掃描過：\n{history_text(item)}\n\n'
                    '要接續上次的審查與修改，還是重新掃描？（網站資料有變動時才需要重新掃描）')
        keep = box.addButton('接續上次', QMessageBox.ButtonRole.AcceptRole)
        again = box.addButton('重新掃描', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return {keep: 'continue', again: 'rescan'}.get(box.clickedButton())

    def run_pipeline(self, html, show=True):
        """本期主頁面 HTML → 掃描本期、前期、基本資料 → 配對。show=False：只存掃描檔（多橋、排程）。回傳是否成功。"""
        page = parse_inspection(html)
        if not page.rows or not page.header.get('檢測日期'):
            if show:
                QMessageBox.information(self, '掃描並配對', '目前頁面不是「檢測缺失主頁面」。\n'
                                        '請在上方輸入橋名按「開始」，或在左側網站開到本期的檢測缺失主頁面。')
            else:
                self.log('本期主頁面讀不到缺失或檢測日期，略過')
            return False
        header = page.header
        if getattr(self, 'agency', ''):
            header['管理機關'] = self.agency                # 查詢結果的管理機關（單位主管自動帶入用）
        if getattr(self, 'place', ''):
            header['所在地'] = self.place                   # 查詢結果的所在縣市＋鄉區（歷史紀錄顯示縣市）
        self.stop_requested = False
        self.set_busy(True)
        if hasattr(self, 'task_banner'):
            self.task_banner.start(f"🔍 正在掃描「{header.get('橋梁名稱', '')}」本期與前期資料…", on_cancel=self.stop)
        started = datetime.now()
        options = dict(progress=self.progress, stopped=lambda: self.stop_requested)
        try:
            self.log(f"掃描本期：{header['橋梁名稱']} {header['檢測日期']}")
            current = scan_inspection(html, self.fetcher, **options)
            for key in ('管理機關', '所在地'):
                if header.get(key):
                    current.header[key] = header[key]
            self.save_json(header, '檢測', current.to_dict())
            try:
                record = find_prior(html, self.fetcher)
            except ValueError as error:
                if '沒有更早的檢測' not in str(error):
                    raise
                record = None                         # 第一次檢測（新建橋梁）：沒有前期，仍依規則修正本期
            prior = self.first_inspection_prior(header) if record is None else \
                self.prebuilt_prior(record, header.get('橋梁名稱', ''))
            if record is None:
                self.log('沒有前期檢測紀錄（第一次檢測）：本期缺失全部視為本期新增，依 Excel 規則修正')
            elif prior is not None:
                self.log(f'前期：{record.date}（{record.inspectors}）沿用之前建檔的掃描，不重新掃描')
            else:
                self.log('由歷史紀錄找出前期並掃描')
                prior = scan_record(record, self.fetcher, **options).to_dict()
                for key in ('管理機關', '所在地'):            # 前期掃描沒有管理機關：沿用本期（存放到同一縣市資料夾）
                    if header.get(key) and not prior['header'].get(key):
                        prior['header'][key] = header[key]
                ok_prior, bad_reason = validate_prior_scan(prior, expected_inventory_id=getattr(record, 'inventory_id', ''))
                if ok_prior:
                    self.save_json(prior['header'], '前期', prior)
                    self.log(f'前期：{record.date}（{record.inspectors}）')
                else:
                    self.log(f'⚠ 前期 {record.date} 掃描不完整（{bad_reason}），本次僅暫供檢視、不存入正式前期快取（下次會自動重掃）')
            inventory = inventory_id(page)
            basic = scan_basic(inventory, self.fetcher, self.fetcher.call,
                               expected_spans=int(header.get('總橋孔數') or 0) or None) if inventory else {}
            if basic:
                self.save_json(header, '基本資料', basic)
                for problem in basic.get('problems', []):
                    self.log(f'基本資料問題：{problem}')
        except Stopped as error:
            self.log(str(error))
            return False
        except SessionExpiredError as error:
            self.log(f'掃描中途網站登入逾時：{error}')
            if not show:
                raise
            self.show_site(True)
            self.view.open(LOGIN_URL)
            QMessageBox.warning(self, '網站登入已逾時', f'{error}\n\n已開啟登入頁，請重新登入後繼續。')
            return False
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'中斷：{error}')
            if show:
                QMessageBox.warning(self, '掃描並配對', f'掃描中斷：{error}')
            return False
        finally:
            if hasattr(self, 'task_banner'):
                self.task_banner.finish()
            self.set_busy(False)
        failed = [r for r in current.rows if not r.ok] + [r for r in prior.get('rows', []) if not r.get('ok', True)]
        for row in failed:
            row = row if isinstance(row, dict) else row.__dict__
            self.log(f"核對異常：{row.get('component')} {row.get('label')}：{row.get('check')}")
        self.log(f'掃描完成（{(datetime.now() - started).total_seconds():.0f} 秒），核對異常 {len(failed)} 列')
        notice = self.current_scan_notice(current.to_dict())
        if show:
            self.load_pairs(prior, current.to_dict())
            if notice:
                QMessageBox.warning(self, '本期檢測紀錄提醒', notice)
        return True

    def current_scan_notice(self, scan):
        """本期掃描的漏檢列、良好與劣化並存列：寫入日誌並回傳提醒文字（程式不刪除、不補登，請到網站處理）。"""
        from ..core.bridge_list import uninspected_lines
        rows = [r for r in scan.get('rows', []) if isinstance(r, dict)]
        missing = uninspected_lines({'rows': [dict(r, mixed_good=False) for r in rows]}, '')
        mixed = uninspected_lines({'rows': [dict(r, uninspected=False) for r in rows]}, '')
        if not missing and not mixed:
            return ''
        parts = []
        if missing and len(missing) == len(rows):
            parts.append('本期各構件都還沒有檢測紀錄（可能尚未填寫）。')
        elif missing:
            parts.append(f'本期有 {len(missing)} 個構件沒有檢測紀錄（漏檢），請到網站補登：\n' + '\n'.join(f'・{m}' for m in missing))
        if mixed:
            parts.append(f'本期有 {len(mixed)} 個構件同時有良好與劣化紀錄；一般以劣化那筆為正式紀錄，'
                         '請到網站刪除良好那筆（程式不會刪除）：\n' + '\n'.join(f'・{m}' for m in mixed))
        for line in missing + mixed:
            self.log(f'⚠ 本期：{line}')
        text = '\n\n'.join(parts)
        if hasattr(self, 'summary'):
            self.summary.setText(text.split('\n')[0])
        return text

    def prebuilt_path(self, date, bridge):
        name = f'{date}-{bridge}-前期.json'
        return self.scan_dir / ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in name)

    def _quarantine_broken_prior(self, path: Path, reason: str):
        """將損毀或不完整的舊前期 JSON 移至備份資料夾（不直接刪除），讓系統能自動重掃自癒。"""
        import shutil
        store_dir = getattr(self, 'store_dir', None)
        backup_root = (
            store_dir.parent / 'backup'
            if store_dir is not None and store_dir.parent != APP_DIR / 'workspace'
            else BACKUP_DIR
        )
        dest_dir = backup_root / '不完整前期備份'
        logger = getattr(self, 'log', lambda _m: None)
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
            dest = dest_dir / f'{stamp}-{path.name}'
            shutil.move(str(path), str(dest))
            try:
                from ..core.scan_index import get_scan_index
                get_scan_index((store_dir, getattr(self, 'scan_dir', None))).drop_file(path)
            except Exception:
                pass
            logger(f'⚠ 偵測到不完整前期檔 {path.name}（{reason}），已備份移至 {dest.name} 並將自動重新掃描')
        except OSError as error:
            logger(f'⚠ 偵測到不完整前期檔 {path.name}（{reason}），略過不沿用（搬移備份失敗：{error}）')

    def prebuilt_prior(self, record, bridge):
        """已掃描過的前期（同橋、同日期）：健康檢查通過才沿用；
        若發現舊版留下的損毀／半殘 JSON，自動移至備份並回傳 None 觸發重掃自癒；
        若二代系統ID不符（同名異橋）僅略過不搬移，保護另一座同名橋的檔案。"""
        name = self.prebuilt_path(record.date, bridge).name
        expected_id = str(getattr(record, 'inventory_id', '') or '').strip()
        logger = getattr(self, 'log', lambda _m: None)
        seen = set()
        for path in [self.prebuilt_path(record.date, bridge)] + self.stored_files(name, getattr(record, 'agency', '')):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except ValueError as error:
                ScanPipelineMixin._quarantine_broken_prior(self, path, f'JSON 格式損毀：{error}')
                continue
            except OSError:
                continue
            ok, reason = validate_prior_scan(data, expected_inventory_id=expected_id)
            if ok:
                return data
            if '二代系統ID不符' in reason:
                logger(f'前期快取略過 {path.name}：{reason}')
                continue
            ScanPipelineMixin._quarantine_broken_prior(self, path, reason)
        return None

    def list_book(self, sheet=''):
        """存放資料夾的「總表名稱」層：這座橋在總表內（有工作表）才分，開啟舊掃描檔時用檔案記錄的總表名稱。"""
        sheet = sheet or getattr(self, 'list_sheet', '')
        loaded = getattr(self, '_sheet_book', None)
        if loaded is not None and loaded[0] == sheet:
            return loaded[1]
        if not sheet:
            return ''
        label = getattr(self, 'list_book_name', None)
        return label() if callable(label) else ''

    def _township_and_book(self, county, header, sheet):
        township = resolve_township_folder(sheet or self.list_sheet, header)
        book = ScanPipelineMixin.list_book(self, sheet)
        return match_existing_township_folder((self.store_dir, self.temp_dir), county, township, book), book

    def store_folder(self, kind, agency='', header=None, sheet=''):
        """scan 存放資料夾：scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\{pre-brigdedata|pre-brigdeFEdata}。"""
        county = resolve_county(agency, header, fallback=self.login_agency)
        if county != '未分縣市':
            self.login_agency = county
        township, book = ScanPipelineMixin._township_and_book(self, county, header, sheet)
        return scan_bucket(self.store_dir, county, township, kind, book)

    def temp_folder(self, kind, agency='', header=None, sheet=''):
        """temp 存放資料夾：temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\{now-brigdedata|now-check|now-output}。"""
        county = resolve_county(agency, header, fallback=self.login_agency)
        if county != '未分縣市':
            self.login_agency = county
        township, book = ScanPipelineMixin._township_and_book(self, county, header, sheet)
        return temp_bucket(self.temp_dir, county, township, kind, book)

    def stored_files(self, pattern, agency=''):
        """存放資料夾中符合 pattern 的檔案（透過增量索引高速查找，避免 500+ 檔時每次 rglob 遍歷整棵資料夾）。"""
        from ..core.scan_index import get_scan_index
        agency = government(agency) or self.login_agency
        store_dir = getattr(self, 'store_dir', None)
        if not store_dir or not Path(store_dir).is_dir():
            return []
        return get_scan_index((store_dir,)).find_stored_files(pattern, store_dir, agency=agency)

    def prior_files(self, bridge):
        """這座橋的前期掃描檔（舊位置 temp\\scan 與新的存放資料夾），依檔名（日期）排序。"""
        pattern = f'*-{self.safe_name(bridge)}-前期.json'
        found = {p.name: p for p in sorted(self.scan_dir.glob(pattern)) if self.scan_dir.is_dir()}
        for path in self.stored_files(pattern):
            found[path.name] = path
        return [found[k] for k in sorted(found)]

    def fetch_basic_values(self, inventory, name='', agency='', date=''):
        """讀基本資料頁（唯讀）並存一份到 scan\\{縣市政府}\\{表中鄉鎮市}\\pre-brigdeFEdata\\{日期}-{橋名}-基本資料.json。"""
        values = parse_basic_data(self.fetcher.get(basic_urls(inventory)['basic'])).values
        folder = self.store_folder(BASIC_FOLDER, agency or values.get('county', ''), header={'所在縣市': values.get('county', '')})
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = str(date or '').strip() or datetime.now().strftime('%Y-%m-%d')
            label = self.safe_name(f"{stamp}-{values.get('bridge_name') or name}-基本資料.json")
            atomic_write_json(folder / label, values, indent=2, ensure_ascii=False)
            self._last_basic_file, self._last_basic_inventory = folder / label, str(inventory)   # 橋孔資料表讀到後補存
            try:
                from ..core.scan_index import get_scan_index
                get_scan_index((getattr(self, 'store_dir', None), getattr(self, 'scan_dir', None))).record_file(folder / label)
            except Exception:
                pass
        except OSError as error:
            self.log(f'基本資料存檔失敗：{error}')
        return values

    def first_inspection_prior(self, header):
        """第一次檢測（歷史紀錄沒有更早的檢測）：空白前期（沒有缺失），存在 temp\\scan（只供這次操作），
        不放進 scan\\縣市政府 的前期資料（仍可依規則修正，不跳錯誤）。"""
        prior = {'header': {'橋梁名稱': header.get('橋梁名稱', ''), '檢測日期': '', '管理機關': header.get('管理機關', ''),
                            '所在地': header.get('所在地', ''), '首次檢測': '是'}, 'rows': [], 'first_inspection': True}
        path = self.scan_dir / self.safe_name(f"0000-00-00-{header.get('橋梁名稱', '')}-前期.json")   # 接續時找得到前期檔
        atomic_write_json(path, prior, indent=2, ensure_ascii=False)
        return prior

    def cached_scan(self, record, bridge, *, repair_trigger: bool = False):
        """一期檢測的唯讀掃描：已建檔且健康檢查通過就沿用，否則掃描並驗證完整後才存檔。回傳 (掃描 dict, 說明)。"""
        saved = self.prebuilt_prior(record, bridge)
        if saved is not None:
            return saved, f'前期 {record.date} 已建檔，不重新掃描'
        scan = scan_record(record, self.fetcher, progress=self.progress, stopped=lambda: self.stop_requested).to_dict()
        scan['prebuilt'] = True
        if repair_trigger:
            scan['repair_trigger'] = True
        for key, value in (('管理機關', getattr(record, 'agency', '')), ('所在地', getattr(record, 'place', ''))):
            if value and not scan['header'].get(key):
                scan['header'][key] = value                       # 歷史紀錄的管理機關：存放到正確的縣市資料夾
        ok, reason = validate_prior_scan(scan, expected_inventory_id=getattr(record, 'inventory_id', ''))
        if not ok:
            saved = self.dump_failed_pages(scan, bridge, record.date)
            raise FetchError(f'前期 {record.date} 掃描不完整（{reason}），未存入快取且未寫入總表，請重新掃描'
                             + (f'；網頁已存供診斷：{saved}' if saved else ''))
        self.save_json(scan['header'], '前期', scan)
        return scan, f"前期 {record.date} 建檔完成（缺失 {sum(len(r.get('defects', [])) for r in scan.get('rows', []))} 筆）"

    def dump_failed_pages(self, scan, bridge, date):
        """掃描不完整時，把讀取失敗那幾列的第一級網頁原始碼存到 user_data\\log\\（供診斷網頁結構；只存檔，不送出任何資料）。"""
        from ..core.local_files import LOG_DIR
        pages = getattr(getattr(self, 'fetcher', None), 'pages', {}) or {}
        urls = [r.get('detail_url') for r in scan.get('rows', []) if isinstance(r, dict) and r.get('ok') is False]
        saved = []
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            for n, url in enumerate(u for u in urls if u in pages):
                path = LOG_DIR / self.safe_name(f'診斷-{date}-{bridge}-第一級-{n + 1}.html')
                path.write_text(f'<!-- {url} -->\n' + str(pages[url][1]), encoding='utf-8')
                saved.append(path.name)
        except OSError:
            return ''
        return '、'.join(saved)

    def this_year(self):
        return str(datetime.now().year)

    def prebuild_prior(self, bridge, history):
        """最新一期不是本年度：把最新一期當作前期先掃描建檔，再重新讀取歷史紀錄看有沒有本年度紀錄。
        回傳本年度紀錄（有的話），沒有回傳 None。"""
        latest = history[0]
        year = self.this_year()
        self.log(f'找不到 {year} 年的檢測紀錄：先以最新一期 {latest.date}（{latest.unit}）作為前期掃描建檔')
        self.summary.setText(f'{bridge.name}：網站上還沒有 {year} 年的定期檢測紀錄。先把最新一期 {latest.date} 當作前期掃描建檔，'
                             '之後建立本年度紀錄時不必再掃描前期。')
        options = dict(progress=self.progress, stopped=lambda: self.stop_requested)
        if self.prebuilt_prior(latest, bridge.name) is not None:
            self.log(f'前期 {latest.date} 已建檔過，不重新掃描')
        else:
            prior = scan_record(latest, self.fetcher, **options).to_dict()
            prior['prebuilt'] = True
            for key, value in (('管理機關', getattr(latest, 'agency', '')), ('所在地', getattr(latest, 'place', ''))):
                if value and not prior['header'].get(key):
                    prior['header'][key] = value
            ok, reason = validate_prior_scan(prior, expected_inventory_id=getattr(latest, 'inventory_id', ''))
            if not ok:
                raise FetchError(f'前期 {latest.date} 掃描不完整（{reason}），未存入快取，請重新掃描')
            self.save_json(prior['header'], '前期', prior)
            self.log(f"前期建檔完成：{latest.date}，缺失 {sum(len(r.get('defects', [])) for r in prior.get('rows', []))} 筆")
        self.log('重新讀取歷史定期檢測紀錄，確認是否已有本年度紀錄')
        history = parse_history(self.fetcher.get(history_url(bridge.inventory_id)))
        return next((r for r in history if r.date.startswith(year)), None)

    def progress(self, index, total, label):
        msg = f'掃描中 {index}／{total}：{label}'
        self.statusBar().showMessage(msg)
        if hasattr(self, 'task_banner') and self.task_banner.isVisible():
            self.task_banner.update_progress(f'🔍 {msg}', current=index, total=total)
        if hasattr(self, '_set_batch_substep'):
            self._set_batch_substep(msg)

    def open_saved(self):
        start = str(self.temp_dir if self.temp_dir.exists() else APP_DIR)
        path, _ = QFileDialog.getOpenFileName(self, '選擇本期掃描檔', start, '本期掃描檔 (*-本期.json *-檢測.json)')
        if path:
            self.load_saved(path)

    def load_saved(self, current_path):
        current_path = Path(current_path)
        current = json.loads(current_path.read_text(encoding='utf-8'))
        head = current.get('header', {})
        if current_path.parent.name == NOW_DATA_FOLDER and not head.get('總表鄉鎮'):
            head['總表鄉鎮'] = current_path.parent.parent.name
            book = current_path.parent.parent.parent.name     # temp\縣市\總表\鄉鎮\now-brigdedata（舊版沒有總表層）
            if not head.get('總表名稱') and not book.endswith(('政府', '未分縣市')) and \
                    current_path.parent.parent.parent.parent != Path(self.temp_dir):
                head['總表名稱'] = book
        bridge = head.get('橋梁名稱', '')
        priors = sorted(list(current_path.parent.glob(f'*-{bridge}-前期.json')) + self.prior_files(bridge),
                        key=lambda p: p.name)
        if not priors:
            QMessageBox.information(self, '開啟掃描檔', f'找不到 {bridge} 的前期掃描檔（*-{bridge}-前期.json）。')
            return
        prior = json.loads(priors[-1].read_text(encoding='utf-8'))
        self.log(f'開啟掃描檔：{current_path.name}、{priors[-1].name}')
        self.load_pairs(prior, current)

    def load_pairs(self, prior_scan, current_scan):
        self.prior_scan, self.current_scan = prior_scan, current_scan
        result = match_scans(prior_scan, current_scan)
        self.good_unable_rows = [
            dict(r) for r in current_scan.get('rows', [])
            if str(r.get('status', '') or '') in ('良好', '無法檢測')
        ]
        self.order = {(r['keys'].get('component_form'), r['keys'].get('component_id')): i
                      for i, r in enumerate(current_scan.get('rows', []))}
        self.auto_pairs = result.pairs
        self.current_header = dict(current_scan.get('header', {}))
        width = str(self.basic_values_saved().get('width_min', '') or '').strip()
        for pair in result.pairs:                # 引道路堤 AC 缺尺寸時以 最小淨寬 × 5m 估算（fill.shape_remark）
            if pair.current is not None and width:
                pair.current.context['_最小淨寬'] = width
        keys = next((r['keys'] for r in prior_scan.get('rows', []) if r['keys'].get('inspect_id')), {})
        current_keys = next((r['keys'] for r in current_scan.get('rows', []) if r['keys'].get('inspect_id')), {})
        self.current_main = (f"https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,"
                             f"{current_keys['inspect_id']}/inventory_id,{current_keys.get('inventory_id', '')}/from,result/"
                             ) if current_keys else ''
        self.prior_main = (f"https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,{keys['inspect_id']}/"
                           f"inventory_id,{keys.get('inventory_id', '')}/from,result/") if keys else ''
        head = current_scan.get('header', {})
        self.list_sheet = head.get('總表鄉鎮', '')      # 開啟的橋沒有記錄工作表時不沿用上一座的
        self._sheet_book = (self.list_sheet, str(head.get('總表名稱') or ''))   # 舊檔沒記錄總表名稱：沿用原本不分總表的位置
        self.current_header, self.prior_header = dict(head), dict(prior_scan.get('header', {}))
        self.current_header.update(self.written_opinion(self.current_header))   # 已寫入網站的意見為準
        if hasattr(self, 'reset_opinion_panel'):
            self.reset_opinion_panel()
        else:
            self.opinion_items = []
        self.inventory = current_keys.get('inventory_id', '')
        self.load_photo_plan(head)
        if hasattr(self, 'update_current_bridge_banner'):
            self.update_current_bridge_banner()
        if hasattr(self, 'update_site_headers'):
            self.update_site_headers()
        county = resolve_county(head.get('管理機關', ''), head, fallback=self.login_agency)
        township = resolve_township_folder(self.list_sheet, head)
        new_check = check_file_path(self.temp_dir, county, township, head.get('檢測日期', ''), head.get('橋梁名稱', ''),
                                    self.list_book())
        legacy_check = review_path(self.review_dir, head.get('橋梁名稱', ''), head.get('檢測日期', ''))
        self.review_file = new_check
        if new_check.exists():
            self.review = Review.load(new_check)
        elif legacy_check.exists():
            self.review = Review.load(legacy_check)
        else:
            self.review = Review(head.get('橋梁名稱', ''), head.get('檢測日期', ''), prior_scan.get('header', {}).get('檢測日期', ''))
        self.apply_review()
        self.log('配對：' + '、'.join(f'{k} {v}' for k, v in result.summary.items()))
        self.fill_items = []
        self.build_fill_plan()                 # 填寫清單同時產生，總表與填寫分頁的狀態一致
        self.overall_filter = TODO if any(self.overall(p)[0] == TODO for p in self.pairs) else '全部'
        self.index = -1
        self.refresh_table()
        self.update_summary()
        self.buttons['export'].setEnabled(True)
        self.refresh_list_status()
        self.load_access()
        self.tabs.setCurrentWidget(self.check_page)
        if self.visible:
            self.open_card(0)                      # 直接從第一筆待處理開始
