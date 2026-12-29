"""連網建檔與照片下載（由 main_window.py 拆出）：BMS2 登入與帳號、搜尋與比對橋梁、批次建檔（基本資料、最近兩期劣化、維修紀錄）、
期別掃描、下載系統劣化照片與 GIS 位置圖截圖。
"""
from __future__ import annotations

import json
import re
import traceback
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
)

from bridgefill.core.local_files import BACKUP_DIR, LOG_DIR
from bridgefill.site.pages import (
    comment_list_url, group_bridges, parse_comment_list, parse_history, parse_repairs, previous_inspection,
)
from bridgefill.site.scan import Stopped, deck_thickness, history_url, repair_url, scan_basic, scan_record, validate_prior_scan
from bridgefill.site.session import LOGGED_IN, LOGIN_URL, LOGOUT_URL, PROBE_JS, UNKNOWN, classify, parse_probe
from bridgefill.ui import credentials, theme
from bridgefill.ui.fetcher import FetchError, SessionExpiredError

from ..core import folders, matching_bridge, photos, repair_list, shortcuts, workspace
from ..core.repair_list import BridgeRow, RepairListError
from ..core.wording import heights_value, roc_year
from ..core.geo import taiwan_lat_lon
from .gis_capture import GisError, capture_location
from .google_capture import capture_google_map
from .main_dialogs import (
    BridgeChoice,
)


def name_variants(name: str) -> list[str]:
    """網站查詢用的橋名寫法：原名 → 去括號說明（蔦松橋(-2) → 蔦松橋）→ 去「-631」「-鄉」等總表註記。"""
    name = str(name or '').strip()
    out = [name]
    no_paren = re.sub(r'[（(][^）)]*[）)]', '', name).strip()
    out.append(no_paren)
    out.append(re.sub(r'\s*-[^-]*$', '', no_paren).strip())
    return [n for n in dict.fromkeys(out) if n]


LOGOUT_WAIT_MS = 20000        # 登出頁載入逾時（未確認登出時提醒使用者）


class SiteBuildMixin:
    """RepairWindow 的連網建檔功能；網站元件、總表與工作資料夾等共用欄位由 RepairWindow 提供。"""

    # ------------------------------------------------------------ 記住帳號密碼
    def login_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('記住帳號密碼')
        listing = QListWidget()
        label, user, secret = QLineEdit(), QLineEdit(), QLineEdit()
        label.setPlaceholderText('例：雲林縣、嘉義縣（空白時用帳號）')
        secret.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox('顯示密碼')
        show.toggled.connect(lambda on: secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        tip = QLabel('可以記住多組帳號密碼，每組加一個標籤。帳號密碼存在 Windows「認證管理員」'
                     '（BridgeFill:bms2:標籤），由 Windows 加密保存，與填報助手共用；'
                     '登入頁開啟時自動填入「預設」那組。「我不是機器人」與「確定登入」仍由你操作。')
        tip.setWordWrap(True)
        save, remove, default = QPushButton('儲存（新增或更新這組）'), QPushButton('刪除選取的帳號'), QPushButton('設為預設')
        theme.primary(save)

        def refresh(select=''):
            listing.clear()
            chosen = credentials.default_label()
            for name, account in credentials.accounts():
                item = QListWidgetItem(f"{name}　（{account}）" + ('　★預設' if name == chosen else ''))
                item.setData(Qt.ItemDataRole.UserRole, name)
                listing.addItem(item)
                if name == select:
                    listing.setCurrentItem(item)
            remove.setEnabled(listing.count() > 0)
            default.setEnabled(listing.count() > 0)

        def picked():
            item = listing.currentItem()
            if item is None:
                return
            name = item.data(Qt.ItemDataRole.UserRole)
            saved = credentials.load(name) or ('', '')
            label.setText(name)
            user.setText(saved[0])
            secret.setText(saved[1])

        def store():
            if not user.text().strip() or not secret.text():
                QMessageBox.information(dialog, '記住帳號密碼', '請輸入帳號與密碼')
                return
            try:
                name = credentials.save(user.text().strip(), secret.text(), label.text().strip())
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, '記住帳號密碼', str(error))
                return
            self.log(f'已記住帳號 {user.text().strip()}（標籤 {name}；密碼存在 Windows 認證管理員）')
            refresh(name)
            self.autofill_login()

        def delete():
            item = listing.currentItem()
            if item is None:
                return
            name = item.data(Qt.ItemDataRole.UserRole)
            credentials.clear(name)
            self.log(f'已刪除記住的帳號（標籤 {name}）')
            label.clear(), user.clear(), secret.clear()
            refresh()

        def make_default():
            item = listing.currentItem()
            if item is not None:
                credentials.set_default(item.data(Qt.ItemDataRole.UserRole))
                refresh(item.data(Qt.ItemDataRole.UserRole))

        listing.currentItemChanged.connect(lambda *_: picked())
        save.clicked.connect(store)
        remove.clicked.connect(delete)
        default.clicked.connect(make_default)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        form = QGridLayout()
        for row, (text, widget) in enumerate((('標籤', label), ('帳號', user), ('密碼', secret))):
            form.addWidget(QLabel(text), row, 0)
            form.addWidget(widget, row, 1)
        form.addWidget(show, 3, 1)
        actions = QHBoxLayout()
        actions.addWidget(save)
        actions.addStretch()
        actions.addWidget(default)
        actions.addWidget(remove)
        layout = QVBoxLayout(dialog)
        layout.addWidget(tip)
        layout.addWidget(QLabel('已記住的帳號'))
        layout.addWidget(listing)
        layout.addLayout(form)
        layout.addLayout(actions)
        layout.addWidget(close)
        dialog.resize(560, 460)
        if not credentials.available():
            for widget in (label, user, secret, save, remove, default):
                widget.setEnabled(False)
            tip.setText(tip.text() + '\n\n這台電腦沒有 Windows 認證管理員，無法使用。')
        refresh(credentials.default_label())
        dialog.exec()

    # ------------------------------------------------------------ 切換帳號
    def _at_login_page(self) -> bool:
        return '/public/public/login' in self.site.url().toString()

    def fill_account_menu(self):
        menu = self.account_menu
        menu.clear()
        found, chosen = credentials.accounts(), credentials.default_label()
        if not found:
            menu.addAction('（尚未記住帳號，請先按下方「記住帳號密碼…」新增）').setEnabled(False)
        for name, account in found:
            text = name if name == account else f'{name}（{account}）'
            menu.addAction(text + ('　★上次使用' if name == chosen else ''), lambda n=name: self.switch_account(n))
        menu.addSeparator()
        menu.addAction('記住帳號密碼…', self.login_dialog)
        menu.addAction('只登出網站', self.logout_site)

    def switch_account(self, label) -> bool:
        """登出目前帳號、開登入頁並填入這個帳號（已在登入頁時直接填入）；驗證與「確定登入」由使用者操作。"""
        if self.busy:
            QMessageBox.information(self, '切換帳號', '目前有作業進行中（建檔或下載），請等完成或按停止後再切換。')
            return False
        credentials.set_default(label)
        self._account_target, self._sent_to_login = label, False
        if not self.settings.site_visible:
            self.set_work_mode(True)
        self.set_browser_visible(True)
        if self._at_login_page():
            self.autofill_login()
            return True
        self.log(f'切換帳號：登出目前帳號，準備改用「{label}」')
        self.site.leave_to(LOGOUT_URL)
        return True

    def autofill_login(self, ok=True):
        """左側網站開到登入頁時填入帳號密碼（不勾驗證、不按登入）；切換帳號時會覆蓋網頁上已填的值。"""
        target = getattr(self, '_account_target', '')
        if not self._at_login_page():
            if target and not ok:
                return                                      # 原本的頁面被登出中斷：等登出頁載入完成
            if target and not self._sent_to_login:          # 登出後停在別的頁：帶到登入頁（只帶一次）
                self._sent_to_login = True
                self.site.leave_to(LOGIN_URL)
            else:
                self._account_target = ''
            return
        self._account_target = ''
        saved = credentials.load()
        if not saved:
            return
        self.site.page().runJavaScript(
            credentials.LOGIN_FILL_JS % (json.dumps(saved[0]), json.dumps(saved[1]), 'true' if target else 'false')
        )
        if target:
            self.log(f'登入頁已填入帳號（標籤 {target}），請勾選驗證後按「確定登入」')

    # ------------------------------------------------------------ 登出
    def logout_site(self):
        """登出 BMS2 網站（同填報助手）：開啟網站的登出頁，左側網站回到登入頁；不刪除本機資料與記住的帳號。
        建檔、下載等作業進行中不登出。"""
        if self.busy:
            QMessageBox.information(self, '登出 BMS2 網站', '目前有作業進行中（建檔或下載），請等完成或按停止後再登出。')
            return False
        text = ('確定登出 BMS2 網站？\n\n登出後左側網站回到登入頁，建檔、下載照片與截取位置圖前需重新登入；'
                '本機資料與記住的帳號不受影響，離線設計可照常使用。')
        if QMessageBox.question(self, '登出 BMS2 網站', text) != QMessageBox.StandardButton.Yes:
            return False
        if not self.settings.site_visible:
            self.set_work_mode(True)
        self.set_browser_visible(True)
        if not getattr(self, '_logout_pending', False):
            self._logout_pending = True
            self.site.loadFinished.connect(self._check_logout)
            QTimer.singleShot(LOGOUT_WAIT_MS, self, self._logout_timeout)
        self.log('登出 BMS2 網站…')
        self.site.leave_to(LOGOUT_URL)
        return True

    def _check_logout(self, ok):
        """登出頁載入後讀取頁面狀態，確定不是已登入畫面才回報已登出。"""
        if not ok:
            return

        def report(raw):
            if self._logout_pending and classify(parse_probe(raw)) not in (LOGGED_IN, UNKNOWN):
                self._end_logout()
                self.log('已登出 BMS2 網站（左側網站回到登入頁）')
        self.site.probe(PROBE_JS, report)

    def _logout_timeout(self):
        if self._logout_pending:
            self._end_logout()
            self.log('⚠ 無法確認是否已登出 BMS2 網站，請看左側網站畫面；仍為登入狀態時請再按一次「登出網站」')

    def _end_logout(self):
        self._logout_pending = False
        self.site.loadFinished.disconnect(self._check_logout)

    def search_bridges(self, word):
        found = []
        for name in name_variants(word):
            found = group_bridges(parse_history(self.fetcher.search(name)))
            if found:
                break
        return found

    def resolve_inventory(self, bridge: BridgeRow, interactive=True):
        target = matching_bridge.clean_id(bridge.inventory_id)
        if target:
            return target
        self.log(f'{bridge.label}：總表沒有二代系統ID，查詢網站「{bridge.name}」')
        found = self.search_bridges(bridge.name)
        res = matching_bridge.disambiguate(found, bridge.name, '', bridge.sheet)
        if res.bridge is not None and not res.ambiguous and (not interactive or res.method in ('exact', 'id')):
            if res.method not in ('exact', 'id') or res.bridge.name != bridge.name:
                self.log(f'{bridge.label}：自動分流 → {res.bridge.name}（系統ID {res.bridge.inventory_id}）：{res.reason}')
            return res.bridge.inventory_id
        if not interactive:
            raise BridgeChoice(res.reason, found)
        chosen = self.ask_choice(bridge.name, found, res.reason)
        if chosen is None:
            self.log(f'{bridge.label}：已略過（未選擇網站上的橋）')
            return ''
        self.log(f'{bridge.label}：手動配對 → {chosen.name}（系統ID {chosen.inventory_id}）')
        return chosen.inventory_id

    def search_site(self):
        name = self.search_box.text().strip() or (self.current.name if self.current else '')
        if not name or self.busy:
            return
        if hasattr(self, 'set_browser_visible'):
            self.set_browser_visible(True)
        self.set_busy(True)
        try:
            found = self.search_bridges(name)
            if not found:
                QMessageBox.information(self, '搜尋網站', f'網站查無「{name}」')
                return
            chosen = found[0] if len(found) == 1 else self.ask_choice(name, found)
            if chosen is None:
                return
            self.log(f'搜尋網站：{chosen.name}（系統ID {chosen.inventory_id}，{chosen.agency}）')
            if not self.site.isVisible():
                self.toggle_site()
            self.site.open(f'https://bms2.iot.gov.tw/bms3/basic/inventory/view/{chosen.inventory_id}/pre_action,/from,/')
            match = next((b for b in self.bridges if b.inventory_id == chosen.inventory_id), None) or \
                next((b for b in self.bridges if shortcuts.norm(b.name) in (shortcuts.norm(chosen.name), shortcuts.norm(name))), None)
            if match:
                self.select_bridge(match)
        except SessionExpiredError as error:
            if hasattr(self, 'set_browser_visible'):
                self.set_browser_visible(True)
            QMessageBox.warning(self, '搜尋網站', f'{error}')
        except (FetchError, ValueError) as error:
            QMessageBox.warning(self, '搜尋網站', f'查詢失敗：{error}\n請確認已在左側網站登入。')
        finally:
            self.set_busy(False)

    # ================================================================ 連網：建立總表
    def build_batch(self, bridges, title):
        if not bridges or self.busy:
            return
        done = sum(1 for b in bridges if b.done)
        box = QMessageBox(self)
        box.setWindowTitle('建立總表資料')
        box.setText(f'「{title}」共 {len(bridges)} 座橋，序號綠色（已建檔）{done} 座。\n'
                    '逐座比對橋梁ID與基本資料、截取 GIS 位置圖、讀取最近兩期劣化與維修紀錄（唯讀）後寫入總表；'
                    '完成的序號標綠色、未完成標黃色，中斷後選「接續」會從未完成的開始。\n'
                    '期間請勿以 Excel 開啟總表檔。')
        go = None
        if done < len(bridges):
            go = box.addButton(f'接續（{len(bridges) - done} 座）', QMessageBox.ButtonRole.AcceptRole)
        again = box.addButton(f'全部重新（{len(bridges)} 座）', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() not in (go, again) or box.clickedButton() is None:
            return
        jobs = bridges if box.clickedButton() is again else [b for b in bridges if not b.done]
        self.build_bridges(jobs, confirm=False)

    def build_bridges(self, bridges, rescan=False, confirm=True):
        bridges = [b for b in bridges if b]
        if not bridges or self.busy:
            return
        path = self.settings.list_path
        if not path:
            QMessageBox.information(self, '建立總表資料', '請先新建或開啟待維修橋梁總表。')
            return
        if confirm and len(bridges) > 1 and QMessageBox.question(
                self, '建立總表資料', f'要建立 {len(bridges)} 座橋的資料嗎？\n（每座需讀取網站多個頁面，可隨時按「■ 停止」）') != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            with open(path, 'r+b'):
                pass
            repair_list.backup(path, BACKUP_DIR / 'repair_list')
        except OSError as error:
            QMessageBox.warning(self, '建立總表資料', f'總表無法寫入（Excel 開著？）：{error}')
            return
        interactive = len(bridges) == 1
        self.set_busy(True)
        self._demolished = []
        results, unmatched, expired = {}, [], False
        try:
            for n, bridge in enumerate(bridges, 1):
                if self.stopped():
                    break
                self.log(f'===== 建立總表 {n}／{len(bridges)}：{bridge.sheet} {bridge.label} =====')
                self.statusBar().showMessage(f'建立總表 {n}／{len(bridges)}：{bridge.label}')
                try:
                    inventory = self.resolve_inventory(bridge, interactive)
                    if not inventory:
                        results[bridge.key] = (bridge, '已略過')
                        self.mark_failed(bridge)
                        continue
                    self.build_one(bridge, inventory, rescan)
                    results[bridge.key] = (bridge, '完成')
                except BridgeChoice as choice:
                    unmatched.append((bridge, choice))
                    results[bridge.key] = (bridge, f'待配對：{choice}')
                    self.log(f'{bridge.label}：{choice}（批次結束後手動配對）')
                    self.mark_failed(bridge)
                except SessionExpiredError as error:
                    expired = True
                    results[bridge.key] = (bridge, str(error))
                    self.log(f'建立總表：BMS2 登入已逾時，停在第 {n}／{len(bridges)} 座（已完成的已寫入總表）')
                    break
                except Stopped as error:
                    results[bridge.key] = (bridge, str(error) or '已停止')
                    self.mark_failed(bridge)
                    break
                except (FetchError, PermissionError, ValueError, OSError, RepairListError) as error:
                    results[bridge.key] = (bridge, f'失敗：{error}')
                    self.log(f'{bridge.label}：建檔失敗：{error}')
                    self.mark_failed(bridge)
                except Exception as error:      # noqa: BLE001
                    results[bridge.key] = (bridge, f'失敗（程式錯誤）：{error}')
                    self.log(f'{bridge.label}：程式錯誤：{traceback.format_exc()}')
                    self.mark_failed(bridge)
            if unmatched and not expired and not self.stop_requested:
                for bridge, inventory in self.match_by_hand(unmatched):
                    try:
                        self.build_one(bridge, inventory, rescan)
                        results[bridge.key] = (bridge, '完成')
                    except SessionExpiredError as error:
                        expired = True
                        results[bridge.key] = (bridge, str(error))
                        break
                    except (Stopped, FetchError, PermissionError, ValueError, OSError, RepairListError) as error:
                        results[bridge.key] = (bridge, f'失敗：{error}')
                        self.log(f'{bridge.label}：建檔失敗：{error}')
        finally:
            self.set_busy(False)
            self.reload_list(quiet=True)
        done = [b for b, why in results.values() if why == '完成']
        failed = [(b, why) for b, why in results.values() if why != '完成']
        summary = f'建立總表：完成 {len(done)}／{len(bridges)} 座'
        self.log(summary + ''.join(f'；{b.label}：{why}' for b, why in failed))
        if expired:
            if not self.site.isVisible():
                self.toggle_site()
            self.site.open(LOGIN_URL)
            QMessageBox.warning(self, '網站登入已逾時（已保存進度）',
                                f'{summary}\n\nBMS2 網站登入已逾時，已完成的橋已寫入總表（序號綠色）。\n'
                                '請在左側重新登入後，再選同一項並按「接續」即可從未完成的橋接續。')
        elif failed:
            QMessageBox.information(self, '建立總表資料', summary + '\n\n未完成（序號已標黃色，下次可接續）：\n' +
                                    '\n'.join(f'・{b.label}：{why}' for b, why in failed[:20]))
        else:
            self.statusBar().showMessage(summary, 10000)
        if self._demolished and not expired:
            self.review_demolished(rescan)

    def mark_failed(self, bridge):
        try:
            repair_list.mark_rows(self.settings.list_path, [bridge], False)
        except RepairListError as error:
            self.log(f'{bridge.label}：序號標色失敗：{error}')

    def match_by_hand(self, unmatched):
        chosen = []
        for bridge, choice in unmatched:
            picked = self.ask_choice(bridge.name, choice.bridges, f'{bridge.sheet} {bridge.label}：{choice}')
            if picked is None:
                self.log(f'{bridge.label}：手動配對略過')
                continue
            self.log(f'{bridge.label}：手動配對 → {picked.name}（系統ID {picked.inventory_id}）')
            chosen.append((bridge, picked.inventory_id))
        return chosen

    def review_demolished(self, rescan=False):
        items = self._demolished
        lines = '\n'.join(f"・{d['bridge'].sheet} 第 {d['bridge'].row} 列：{d['bridge'].name}（ID {d['id']}；系統名稱：{d['site']}）"
                          for d in items)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('已拆除的橋梁')
        box.setText(f'以下 {len(items)} 座橋在系統中標示為「已拆除」，可能是二代系統ID 填錯或已改建新橋：\n\n{lines}\n\n'
                    '請在總覽頁修正「二代系統ID」或橋名並儲存回總表後，按「重新掃描異動」只重建有改過的橋。')
        again = box.addButton('重新掃描異動', QMessageBox.ButtonRole.AcceptRole)
        box.addButton('不用，維持現狀', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not again:
            return
        self.reload_list(quiet=True)
        jobs = []
        for d in items:
            old = d['bridge']
            now = next((b for b in self.bridges if b.sheet == old.sheet and b.row == old.row), None)
            if now is None or (now.inventory_id == d['id'] and now.name == old.name):
                self.log(f'已拆除檢核：{old.sheet} {old.label} 的 ID 與橋名都沒有改變，未重新掃描')
                continue
            jobs.append(now)
        if not jobs:
            QMessageBox.information(self, '已拆除的橋梁', '總表中這些橋的二代系統ID 與橋名都沒有改變，未重新掃描。')
            return
        self.build_bridges(jobs, rescan=rescan, confirm=False)

    def period_scan(self, record, inventory, cached, label, bridge):
        if cached and (cached.get('header') or {}).get('檢測日期') == record.date and \
                validate_prior_scan(cached, expected_inventory_id=inventory)[0]:
            self.log(f'{bridge.label}：{label} {record.date} 已建檔，不重新掃描')
            return cached
        scan = scan_record(record, self.fetcher, progress=self.progress(f'{bridge.name} {label}'),
                           stopped=self.stopped).to_dict()
        for key, value in (('管理機關', getattr(record, 'agency', '')), ('所在地', getattr(record, 'place', ''))):
            if value and not scan['header'].get(key):
                scan['header'][key] = value
        ok, reason = validate_prior_scan(scan, expected_inventory_id=getattr(record, 'inventory_id', '') or inventory)
        if not ok:
            saved = self.dump_failed_pages(scan, bridge, f'{label}-{record.date}')
            raise FetchError(f'{label} {record.date} 掃描不完整（{reason}），未存檔且未寫入總表，請重新建檔'
                             + (f'；網頁已存供診斷：{saved}' if saved else ''))
        defects = sum(len(r.get('defects', [])) for r in scan.get('rows', []))
        self.log(f'{bridge.label}：{label} {record.date} 建檔完成（缺失 {defects} 筆）')
        return scan

    def dump_failed_pages(self, scan, bridge, tag):
        pages = getattr(self.fetcher, 'pages', {}) or {}
        urls = [r.get('detail_url') for r in scan.get('rows', []) if isinstance(r, dict) and r.get('ok') is False]
        saved = []
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            for n, url in enumerate(u for u in urls if u in pages):
                target = LOG_DIR / folders.safe(f'診斷-{tag}-{bridge.name}-第一級-{n + 1}.html')
                target.write_text(f'<!-- {url} -->\n' + str(pages[url][1]), encoding='utf-8')
                saved.append(target.name)
        except OSError:
            pass
        return '、'.join(saved)

    def comment_heights(self, inventory, bridge):
        try:
            rows = parse_comment_list(self.fetcher.get(comment_list_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except Exception as error:      # noqa: BLE001
            self.log(f'{bridge.label}：歷年檢測員意見讀取失敗：{error}')
            return {}
        return {r['date']: h for r in rows if (h := heights_value(r.get('opinion')))}

    def repair_triggers(self, history, repairs, before_year, cached, inventory, bridge):
        found = {}
        for record in repairs or []:
            if record.year is None or not before_year or record.year >= before_year or record.inspect_date in found:
                continue
            target = next((r for r in history if r.date == record.inspect_date and r.edit_url), None)
            if target is None:
                continue
            try:
                found[record.inspect_date] = self.period_scan(target, inventory, cached.get(record.inspect_date),
                                                              f'{record.year}年維修前檢測', bridge)
            except (FetchError, PermissionError, ValueError) as error:
                self.log(f'{bridge.label}：{record.year}年維修前的檢測 {target.date} 讀取失敗：{error}')
        return found

    def build_one(self, bridge: BridgeRow, inventory: str, rescan=False) -> bool:
        """一座橋：基本資料＋GIS 位置圖＋最近兩期劣化與維修紀錄 → 存資料夾 → 產生 cad.json → 寫回總表。"""
        history = parse_history(self.fetcher.get(history_url(inventory)))
        latest_rec = history[0] if history else None
        prior_rec = previous_inspection(history, latest_rec.inspect_id, latest_rec.date) if latest_rec else None
        if latest_rec:
            self.log(f'{bridge.label}：最新期 {latest_rec.date}' + (f'、前一期 {prior_rec.date}' if prior_rec else '（沒有前一期）'))
        else:
            self.log(f'{bridge.label}：系統ID {inventory} 沒有定期檢測紀錄（新建橋梁），只比對基本資料')
        old_folder = self.folder_of(bridge)
        cached = workspace.load(old_folder) if old_folder and not rescan else None
        latest = self.period_scan(latest_rec, inventory, cached.latest if cached else None, '最新期', bridge) \
            if latest_rec else None
        prior = self.period_scan(prior_rec, inventory, cached.prior if cached else None, '前一期', bridge) \
            if prior_rec else None
        head = (latest or {}).get('header') or {}
        spans = re.sub(r'\D', '', str(head.get('總橋孔數', '')))
        self.statusBar().showMessage(f'{bridge.name}：讀取基本資料…')
        basic = scan_basic(inventory, self.fetcher.get, self.fetcher.call, int(spans) if spans else None)
        if self.settings.deck_on_build:
            try:
                deck = deck_thickness(inventory, self.fetcher.get, self.fetcher.call)
                basic['deck'] = deck.get('value', '')
                basic['deck_spans'] = deck.get('spans', {})
                basic['bottom_slab'] = deck.get('bottom', '')      # 箱涵底板厚
                for problem in deck.get('problems') or []:
                    self.log(f'{bridge.label}：橋面板厚：{problem}')
                if len(set(deck.get('spans', {}).values())) > 1:
                    self.log(f"{bridge.label}：各孔橋面板厚不同（" + '、'.join(f'{k}={v}' for k, v in deck['spans'].items())
                             + f"），總表填最多孔的 {deck.get('value', '')} m")
            except (Stopped, SessionExpiredError):
                raise
            except Exception as error:      # noqa: BLE001
                self.log(f'{bridge.label}：橋面板厚讀取失敗：{error}')
        basic['comment_heights'] = self.comment_heights(inventory, bridge)
        try:
            repairs = parse_repairs(self.fetcher.get(repair_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except (FetchError, PermissionError, ValueError) as error:
            repairs = None
            self.log(f'{bridge.label}：過去維修紀錄讀取失敗（{error}），過去維修紀錄不更新')
        before = roc_year((prior or latest or {}).get('header', {}).get('檢測日期'))
        triggers = self.repair_triggers(history, repairs, before, cached.triggers if cached else {}, inventory,
                                        bridge) if repairs else {}
        values = basic.get('values') or {}
        cad = values.get('cad') or {}
        county = folders.county_of(latest_rec.agency if latest_rec else '', cad.get('管理機關'), head.get('管理機關'),
                                   cad.get('所在縣市'), head.get('所在縣市'), values.get('county'))
        expected = folders.bridge_folder(self.settings.work_root, county, bridge.book, bridge.sheet, bridge.item,
                                         bridge.name, self.settings.layout)
        if old_folder and old_folder != expected and not expected.exists() and \
                old_folder.relative_to(self.settings.work_root).parts[0] == folders.DEFAULT_COUNTY:
            expected.parent.mkdir(parents=True, exist_ok=True)
            old_folder.replace(expected)
        folder = folders.ensure(expected)
        site_name = head.get('橋梁名稱', '') or values.get('bridge_name', '')
        workspace.save_meta(folder, inventory_id=inventory, county=county, book=bridge.book, sheet=bridge.sheet,
                            item=bridge.item, name=bridge.name, site_name=site_name,
                            code=head.get('橋梁編號', ''), agency=latest_rec.agency if latest_rec else '')
        workspace.save_basic(folder, inventory, head, basic, asdict(latest_rec) if latest_rec else None)
        if latest:
            workspace.save_scan(folder, '最新期', latest)
        if prior:
            workspace.save_scan(folder, '前一期', prior)
        if repairs is not None:
            workspace.save_repairs(folder, repairs)
        for date, scan in triggers.items():
            workspace.save_trigger(folder, date, scan)
        problems = [f'最新期：{p}' for p in (latest or {}).get('problems') or []] + list(basic.get('problems') or [])
        for p in problems[:10]:
            self.log(f'{bridge.label}：讀取提醒：{p}')
        # 步驟 3：讀取基本資料時自動截取 GIS 位置圖（已有且非強制重掃時略過）
        loc_file = folder / folders.LOCATION / workspace.LOCATION_FILE
        if self.settings.gis_on_build and not self.stopped() and (rescan or not loc_file.is_file()):
            try:
                self.capture_location(bridge, folder, inventory, source=self.settings.gis_source)
            except GisError as error:
                self.log(f'{bridge.label}：位置圖截圖失敗：{error}')
        if self.settings.photos_on_build and latest and not self.stopped():
            self.download_photos(bridge, folder)
        data = workspace.load(folder)
        workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
        self.write_list(bridge, data)
        if matching_bridge.is_demolished(f'{site_name} {bridge.name}'):
            self._demolished.append({'bridge': bridge, 'id': inventory, 'site': site_name})
        self.log(f'{bridge.label}：建檔完成 → {folder}')
        if bridge is self.current or (self.current and bridge.key == self.current.key):
            self.show_bridge()
        return True

    def write_list(self, bridge, data, backup_dir=None):
        values = data.list_values()
        for note in values.get('_notes') or []:
            self.log(f'{bridge.label}：{note}')
        report = repair_list.write_rows(self.settings.list_path, [(bridge, values)], backup_dir=backup_dir)
        for line in report:
            self.log(f'總表：{line}')

    # ================================================================ 連網：照片與位置圖
    def download_photos_for(self, bridges):
        bridges = [b for b in bridges if b]
        if not bridges or self.busy:
            return
        self.set_busy(True)
        try:
            for bridge in bridges:
                if self.stopped():
                    break
                folder = self.folder_of(bridge)
                if folder is None:
                    QMessageBox.information(self, '下載系統照片', f'{bridge.label} 尚未建檔，請先執行「① 建立總表資料」。')
                    continue
                self.download_photos(bridge, folder)
                # 同步刷新 cad.json（寫入剛下載好的本機劣化圖片路徑）
                data = workspace.load(folder)
                workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
        except SessionExpiredError as error:
            if hasattr(self, 'set_browser_visible'):
                self.set_browser_visible(True)
            QMessageBox.warning(self, '下載系統照片', f'{error}')
        finally:
            self.set_busy(False)
            self.show_bridge()

    def download_photos(self, bridge, folder):
        data = workspace.load(folder)
        items = photos.plan(data.latest, '最新期') + photos.plan(data.prior, '前一期')
        if not items:
            self.log(f'{bridge.label}：掃描檔沒有劣化照片網址（沒有照片，或需重新建立總表）')
            return 0
        root = data.photo_root
        photos.write_index(root, items)
        got, skipped, errors = 0, 0, []
        for n, item in enumerate(items, 1):
            if self.stopped():
                errors.append('使用者停止')
                break
            dest = root / item.file
            if dest.is_file() and dest.stat().st_size > 0:
                skipped += 1
                continue
            self.statusBar().showMessage(f'{bridge.name}：下載劣化照片 {n}／{len(items)}')
            try:
                self.fetcher.download_file(item.url, dest)
                self.fetcher.pause(getattr(self.fetcher, 'delay_ms', 300))
                got += 1
            except SessionExpiredError:
                raise
            except (FetchError, PermissionError, OSError) as error:
                errors.append(f'{Path(item.file).name}：{error}')
        self.log(f'{bridge.label}：劣化照片 {len(items)} 張，下載 {got}、已存在 {skipped}' +
                 (f'、失敗 {len(errors)}' if errors else ''))
        for e in errors[:5]:
            self.log(f'  {e}')
        return got

    def capture_google(self, bridge, ask=True):
        """依 GPS 座標以 Google 地圖截取位置圖（不需登入網站）。"""
        self.capture_gis(bridge, ask=ask, source='google')

    def capture_gis(self, bridge, ask=False, source='system'):
        if bridge is None or self.busy:
            return
        folder = self.folder_of(bridge)
        inventory = (workspace.load(folder).inventory_id if folder else '') or bridge.inventory_id
        if not inventory and source != 'google':
            QMessageBox.information(self, 'GIS 位置圖', f'{bridge.label} 沒有系統ID：請先「建立總表資料」或在總覽填入二代系統ID；'
                                    '或改用「Google 地圖」依座標截圖。')
            return
        if folder is None:
            folder = self.folder_of(bridge, create=True)
        self.set_busy(True)
        try:
            path = self.capture_location(bridge, folder, inventory, review=True if ask else None, source=source)
            if path:
                data = workspace.load(folder)
                workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
        except GisError as error:
            QMessageBox.warning(self, 'GIS 位置圖', str(error))
        finally:
            self.set_busy(False)
            self.show_bridge()

    def bridge_lat_lon(self, bridge, folder):
        """(緯度, 經度)：總表的橋頭 GPS 座標優先，沒有時用系統讀到的。"""
        values = bridge.values or {}
        found = taiwan_lat_lon(values.get('lat'), values.get('lon'))
        if found is None and folder:
            read = workspace.load(folder).list_values()
            found = taiwan_lat_lon(read.get('lat'), read.get('lon'))
        return found

    def capture_location(self, bridge, folder, inventory, review=None, source='system'):
        """source：system 系統 GIS；google 依座標開 Google 地圖；fallback 系統失敗時改用 Google。"""
        if source == 'fallback':
            try:
                return self.capture_location(bridge, folder, inventory, review)
            except GisError as error:
                self.log(f'{bridge.label}：系統 GIS 截圖失敗（{error}），改用 Google 地圖')
                source = 'google'
        s = self.settings
        dest = Path(folder) / folders.LOCATION / workspace.LOCATION_FILE
        review = s.gis_review if review is None else review
        options = dict(auto=not review, parent=self, width=s.gis_width, height=s.gis_height, zoom=s.gis_zoom,
                       offset=s.gis_offset, title=bridge.label)
        if source == 'google':
            point = self.bridge_lat_lon(bridge, folder)
            if point is None:
                raise GisError(f'{bridge.label} 沒有可用的 GPS 座標：請先「建立總表資料」，或在總覽填入橋頭 GPS 經度、緯度。')
            path = capture_google_map(self.profile, *point, dest, kind=s.gis_map_type, inventory_id=inventory, **options)
        else:
            path = capture_location(self.profile, inventory, dest, **options)
        if path:
            self.log(f'{bridge.label}：位置圖已存 {path}')
        return path
