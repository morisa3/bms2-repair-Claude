"""② 回填網站：填寫計畫、缺規則補充、送出與回讀核對 Mixin。"""
import json
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMessageBox, QTableWidgetItem

from ..core.editing import load_rules, rules_file
from ..core.fill import (
    DONE, FAILED, PENDING as FILL_PENDING, READY, REVIEW, FillLog, build_plan, fill_log_path, plan_item,
)
from ..core.opinion import heights
from ..core.rule_add import NO_RULE, similar_existing_rules, suggest_rule
from ..core.storage import output_file_path, resolve_county, resolve_township_folder, write_completed_output
from ..site.scan import Stopped, inventory_id, scan_inspection
from . import theme
from .fetcher import FetchError
from .filler import FillError, SiteFiller
from .ui_constants import NETWORK_FAILURES, component_label, format_fill_changes, run_bg, short_fill_source


class FillMixin:
    def build_fill_plan(self):
        if not self.pairs or (self.busy and not self.sending):    # 背景送出中仍可整理目前開著的橋（不用網站）
            return
        log_dir = self.review_file.parent if self.review_file is not None else self.review_dir
        self.fill_log = FillLog(fill_log_path(log_dir, self.review.bridge, self.review.current_date))
        self.fill_items = build_plan(self.pairs, self.review, self.rules, self.fill_log)
        if self.add_missing_rules():
            self.fill_items = build_plan(self.pairs, self.review, self.rules, self.fill_log)
        self.refresh_fill_table()
        self.refresh_table()
        self.update_summary()
        if hasattr(self, 'auto_fill_urgent_custom_fields'):
            self.auto_fill_urgent_custom_fields(force=False)

    def save_completed_output(self, export_pairs, export_review, heights_rows=None, access_texts=None,
                              custom_rows=None, excel_target=None, is_skip_fix=False):
        """將核對完成資料（比對結果＋淨高＋下橋路徑＋其他自定義資料＋檢測員意見）整合輸出成單一檔案：
        temp\\{縣市政府}\\{表中鄉鎮市}\\now-output\\{日期}-{橋名}-完成.json。"""
        head = self.current_header or {}
        bridge = self.review.bridge or head.get('橋梁名稱', '')
        date = self.review.current_date or head.get('檢測日期', '')
        if not bridge:
            return None
        county = resolve_county(head.get('管理機關', ''), head, fallback=self.login_agency)
        township = resolve_township_folder(self.list_sheet, head)
        book = self.list_book() if hasattr(self, 'list_book') else ''
        out_path = output_file_path(self.temp_dir, county, township, date, bridge, book)

        comparison = []
        for pair in export_pairs or []:
            dec = export_review.decision(pair) if export_review is not None else None
            p_def, c_def = pair.prior, pair.current
            comparison.append({
                'key': pair.key,
                'component': (c_def or p_def).display if (c_def or p_def) else '',
                'code': (c_def or p_def).code if (c_def or p_def) else '',
                'position': str(((c_def or p_def).context or {}).get('位置') or '').strip() if (c_def or p_def) else '',
                'auto_kind': pair.kind,
                'final_kind': dec.kind if dec else pair.kind,
                'review_status': dec.status if dec else '',
                'review_note': dec.note if dec else '',
                'prior': {
                    'deru': p_def.deru,
                    'deterioration': p_def.deterioration,
                    'remark': p_def.remark,
                    'amount': p_def.fields.get('amount', ''),
                    'unit': p_def.fields.get('unit', ''),
                    'repaired': p_def.repaired,
                } if p_def else None,
                'current': {
                    'deru': c_def.deru,
                    'deterioration': export_review.value(pair, 'deterioration') if export_review else c_def.deterioration,
                    'method': export_review.value(pair, 'method') if export_review else c_def.fields.get('method', ''),
                    'remark': export_review.value(pair, 'remark') if export_review else c_def.remark,
                    'amount': export_review.value(pair, 'amount') if export_review else c_def.fields.get('amount', ''),
                    'unit': export_review.value(pair, 'unit') if export_review else c_def.fields.get('unit', ''),
                } if c_def else None,
            })

        access_path, access_aux = access_texts if access_texts else ('', '')
        special_note = self.access_note.text().strip() if hasattr(self, 'access_note') else ''
        schema = self.active_sheet_schema() if hasattr(self, 'active_sheet_schema') else None
        basic_saved = self.basic_values_saved() if hasattr(self, 'basic_values_saved') else {}
        cur_scan = getattr(self, 'current_scan', None) or {}
        from ..core import bridge_list as _bl
        payload = {
            'version': 2,
            'exported_at': datetime.now().isoformat(timespec='seconds'),
            'bridge': bridge,
            'inventory_id': getattr(self, 'inventory', ''),
            'county': county,
            'township': township,
            'current_date': date,
            'prior_date': self.review.prior_date,
            'mode': 'skip_fix_fuzzy' if is_skip_fix else 'normal',
            'excel_report': str(excel_target) if excel_target else '',
            'header': {
                'current': dict(self.current_header or {}),
                'prior': dict(self.prior_header or {}),
            },
            'comparison': comparison,
            'heights': [list(row) for row in (heights_rows or [])],
            'access': {
                'access_path': access_path,
                'access_aux': access_aux,
                'special_note': special_note,
            },
            'custom_fields': {
                'schema': schema.name if schema else '',
                'year': schema.year if schema else None,
                'values': dict(self.export_custom_values_map()) if hasattr(self, 'export_custom_values_map') else {},
                'rows': [{'label': k, 'value': v} for k, v in (custom_rows or [])],
            },
            'opinion': dict(export_review.opinion) if export_review is not None else {},
            'sync_snapshot': {
                'basic': dict(basic_saved or {}),
                'railing': _bl.railing_height(cur_scan),
                'photos_done': True if (hasattr(self, 'photos_done') and self.photos_done(bridge)) else None,
                'session_done': bool(self.session_done()) if hasattr(self, 'session_done') else False,
            },
        }
        return write_completed_output(out_path, payload)

    def fill_item_for(self, pair):
        """這一筆在填寫清單中的狀態（清單尚未產生時即時計算）。"""
        if pair is None or pair.current is None:
            return None
        found = next((i for i in self.fill_items if i.key == pair.key), None)
        return found or plan_item(pair, self.review, self.rules)

    def refresh_fill_status(self):
        if self.card.pair is not None:
            self.card.set_fill_status(self.fill_item_for(self.card.pair))

    def _rule_sheet_hint(self, component):
        """從已載入的本機規則中推測該構件所屬的 v3 工作表名稱（不開啟本機 Excel 檔）。"""
        for r in (getattr(self, '_local_rules', None) or self.rules or ()):
            if component in (r.get('components') or ()):
                src = str(r.get('source') or '').split()[0]
                if src and not src.startswith('雲端'):
                    return src
        return str(component or '').strip()

    def _existing_rule_keywords(self, rule_id):
        """查出既有規則 ID 的「任一關鍵字」字串，供「既有規則擴建」對照顯示。"""
        rid_prefix = str(rule_id or '').strip()
        if not rid_prefix:
            return ''
        for r in (getattr(self, '_local_rules', None) or self.rules or ()):
            rid = str(r.get('rule_id') or '').strip()
            if rid == rid_prefix or rid.startswith(rid_prefix + '/'):
                kw = str((r.get('structured') or {}).get('任一關鍵字') or '').strip()
                if kw:
                    return kw
        return ''

    def add_missing_rules(self):
        """v5.5 雲端優先規則分流（全程靜默、不彈窗、不改寫本機既有 Excel）：
        - 無相似既有規則（score < 50）：自動靜默寫入 Google 試算表「新增規則清單」，並即時合併至本機檢核規則生效；
        - 有相似既有規則（score >= 50）：自動靜默寫入 Google 試算表「既有規則擴建」，既有表單不更動，留待累積後匯出整理。
        回傳是否有即時合併新的雲端規則（供 build_fill_plan 重算）。"""
        from ..core.rule_cloud import (
            RulesCloudError, build_cloud_expansion_row, build_cloud_rule_row, cloud_rows_to_rules,
        )
        reported = getattr(self, '_cloud_reported_rules', None)
        if reported is None:
            reported = self._cloud_reported_rules = set()
        declined = getattr(self, 'declined_rules', None) or set()

        additions, seen = [], set()
        for item in self.fill_items:
            if not item.reason.startswith(NO_RULE):
                continue
            rule = suggest_rule(item.pair.current, self.rules)
            if not rule:
                continue
            key = (rule['component'], rule['劣化類型'], rule['劣化樣態'])
            if key in seen or key in reported or key in declined:
                continue
            seen.add(key)
            rule['origin'] = f'{self.review.bridge} {self.review.current_date} ID {item.method_id}「{item.pair.current.remark.strip()}」；'
            additions.append((key, rule))
        if not additions:
            return False

        new_rows, exp_rows = [], []
        for key, rule in additions:
            reported.add(key)
            sims = similar_existing_rules(rule, self.rules, limit=1)
            best_sim = sims[0] if sims else None
            if best_sim and best_sim.get('score', 0) >= 50:
                existing_kw = self._existing_rule_keywords(best_sim.get('rule_id', ''))
                exp_rows.append(build_cloud_expansion_row(
                    best_sim, rule, origin=rule.get('origin', ''), existing_keywords=existing_kw,
                ))
            else:
                sheet_hint = self._rule_sheet_hint(rule.get('component', ''))
                new_rows.append(build_cloud_rule_row('', sheet_hint, rule, source_label='自動偵測新增'))

        cfg = self.rules_cloud_config() if hasattr(self, 'rules_cloud_config') else {}
        client = self.rules_cloud_client() if hasattr(self, 'rules_cloud_client') else None
        if client is None or not cfg.get('auto', True):
            note_parts = []
            if new_rows:
                note_parts.append(f'新增規則 {len(new_rows)} 條')
            if exp_rows:
                note_parts.append(f'既有規則擴建 {len(exp_rows)} 條')
            reason_txt = '尚未設定 Google 規則管理表連線' if client is None else '已關閉雲端自動同步'
            self.log(f'偵測到未收錄劣化（{"、".join(note_parts)}），因{reason_txt}暫未寫入雲端（本機 Excel 維持不變）')
            return False

        added_cloud_ok = 0
        exp_cloud_ok = 0
        if new_rows:
            try:
                res = run_bg(client.append_rules, new_rows)
                added_cloud_ok = int(res.get('added', 0) or 0)
                if res.get('sheet_url'):
                    cfg['sheet_url'] = res['sheet_url']
                    self.remember_setting('rules_cloud', cfg)
                self.log(
                    f"雲端規則自動記錄：寫入「新增規則清單」{added_cloud_ok} 條"
                    + (f"（略過重複 {res.get('skipped', 0)} 條）" if res.get('skipped') else '')
                )
            except RulesCloudError as error:
                self.log(f'寫入 Google「新增規則清單」失敗：{error}')

        if exp_rows:
            ok_exp, _exp_msg = self.sync_expansions_to_cloud(exp_rows, force=True)
            if ok_exp:
                exp_cloud_ok = len(exp_rows)

        # 將本次新寫入「新增規則清單」的規則即時合併入檢核規則集（不更動本機 Excel）
        merged_new = False
        if new_rows:
            fresh_rules = cloud_rows_to_rules(new_rows)
            if fresh_rules:
                cache = list(getattr(self, '_cloud_rules_cache', ()) or ())
                cache.extend(fresh_rules)
                self._cloud_rules_cache = cache
                prev_len = len(self.rules)
                self.apply_merged_rules(rebuild_plan=False)
                merged_new = len(self.rules) > prev_len

        parts = []
        if new_rows:
            parts.append(f'新增規則清單 {len(new_rows)} 條')
        if exp_rows:
            parts.append(f'既有規則擴建 {len(exp_rows)} 條')
        if parts and (added_cloud_ok or exp_cloud_ok or merged_new):
            summary_msg = f"☁ 已自動記錄至 Google 規則表（{'、'.join(parts)}；本機 Excel 未更動）"
            self.statusBar().showMessage(summary_msg, 8000)
            if self.isVisible():
                theme.show_toast(self, summary_msg, kind='info')
        return merged_new

    def confirm_new_rules(self, additions):
        """舊版互動式確認接口（v5.5 起已改為靜默寫入 Google 試算表，不再彈窗）。"""
        return False

    def set_fill_filter(self, key):
        self.fill_filter = key
        self.refresh_fill_table()

    def refresh_fill_table(self):
        """② 回填網站：逐行色標差異顯示，清楚區分「✓ 已確認可送出」與「⏳ 尚未確認」。"""
        listed = [i for i in self.fill_items if i.status in (READY, DONE, FILL_PENDING, FAILED)]
        chosen = self.fill_component.currentData() if self.fill_component.count() else None
        names = list(dict.fromkeys(i.pair.current.component for i in listed))
        self.fill_component.blockSignals(True)
        self.fill_component.clear()
        total_ready = sum(i.status == READY for i in listed)
        confirmed_ready = sum(i.status == READY and self.confirmed(i.pair) for i in listed)
        unconfirmed_ready = total_ready - confirmed_ready
        self.fill_component.addItem(f'全部構件（已確認 {confirmed_ready}／可填寫 {total_ready}）', None)
        for name in names:
            c_ready = sum(i.status == READY and self.confirmed(i.pair) and i.pair.current.component == name for i in listed)
            t_ready = sum(i.status == READY and i.pair.current.component == name for i in listed)
            self.fill_component.addItem(f'{name}（已確認 {c_ready}／{t_ready}）', name)
        index = self.fill_component.findData(chosen) if chosen else 0
        self.fill_component.setCurrentIndex(max(index, 0))
        self.fill_component.blockSignals(False)
        chosen = self.fill_component.currentData()

        pill_nums = {
            'confirmed': confirmed_ready,
            'unconfirmed': unconfirmed_ready,
            'done': sum(i.status == DONE for i in listed),
            'issue': sum(i.status in (FILL_PENDING, FAILED) for i in listed),
            'all': len(listed),
        }
        for fkey, (fb, flabel, fbg) in getattr(self, 'fill_filter_buttons', {}).items():
            fb.setText(f'{flabel} {pill_nums.get(fkey, 0)}')
            fb.setChecked(fkey == getattr(self, 'fill_filter', 'all'))
            t = theme.tokens()
            fb.setStyleSheet(
                f'QPushButton{{background:{theme.adapt_bg(fbg)}; color:{t["text"]}; border:1px solid {t["border_strong"]}; border-radius:13px;'
                f' padding:3px 10px; min-height:20px; font-weight:bold; font-size:9pt;}}'
                f' QPushButton:checked{{border:2px solid {t["accent"]}; color:{t["accent_fg"]};}}'
            )

        def _matches_fill_filter(item):
            flt = getattr(self, 'fill_filter', 'all')
            if flt == 'confirmed':
                return item.status == READY and self.confirmed(item.pair)
            if flt == 'unconfirmed':
                return item.status == READY and not self.confirmed(item.pair)
            if flt == 'done':
                return item.status == DONE
            if flt == 'issue':
                return item.status in (FILL_PENDING, FAILED)
            return True

        self.fill_visible = [
            i for i in listed
            if (chosen is None or i.pair.current.component == chosen) and _matches_fill_filter(i)
        ]
        # 已確認可送出排最前面，方便一眼檢核即將寫入的項目
        order_rank = lambda it: (
            0 if (it.status == READY and self.confirmed(it.pair)) else
            1 if it.status in (FILL_PENDING, FAILED) else
            2 if it.status == READY else 3
        )
        self.fill_visible.sort(key=order_rank)

        self.fill_table.setRowCount(len(self.fill_visible))
        for row, item in enumerate(self.fill_visible):
            current = item.pair.current
            is_conf = self.confirmed(item.pair)
            if item.status == READY:
                st_text = '✓ 可送出' if is_conf else '⏳ 未確認'
                bg_color = '#e2efda' if is_conf else '#fffaf0'
                st_fg = '#1b5e20' if is_conf else '#8a4500'
            elif item.status == DONE:
                st_text, bg_color, st_fg = '✓ 已送出', '#ddebf7', '#00549e'
            elif item.status == FILL_PENDING:
                st_text, bg_color, st_fg = '⚠ 待確認', '#f8cbad', '#9a3412'
            else:
                st_text, bg_color, st_fg = '✕ 失敗', '#fde7e7', '#c42b1c'

            bg_color = theme.adapt_bg(bg_color)
            st_fg = theme.adapt_fg(st_fg)
            comp_text = f'{component_label(item.pair)}\n{current.code or "—"}'
            plain_diff, html_diff = format_fill_changes(item)
            src_short = short_fill_source(item)
            full_tip = '\n'.join(x for x in (
                f'狀態：{st_text}（網站 ID：{item.method_id}）',
                f'構件：{component_label(item.pair)}　編號：{current.code or "—"}',
                plain_diff,
                '說明：' + '；'.join(x for x in (item.message, item.reason) if x),
                '（雙擊此列回到 ① 核對缺失修改或確認）',
            ) if x)

            c0 = QTableWidgetItem(st_text)
            c0.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            f0 = c0.font()
            f0.setBold(True)
            c0.setFont(f0)
            c0.setForeground(QColor(st_fg))

            c1 = QTableWidgetItem(comp_text)
            c1.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

            c2 = QTableWidgetItem(plain_diff)
            c2.setData(theme.HTML_ROLE, html_diff)

            c3 = QTableWidgetItem(src_short)
            c3.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if src_short.startswith('✎'):
                c3.setForeground(QColor('#00549e'))
            elif src_short.startswith('✓'):
                c3.setForeground(QColor('#1b5e20'))

            for col, cell in enumerate((c0, c1, c2, c3)):
                cell.setBackground(QColor(bg_color))
                cell.setToolTip(full_tip)
                self.fill_table.setItem(row, col, cell)
        self.fill_table.resizeRowsToContents()

        counts = {}
        for item in self.fill_items:
            counts[item.status] = counts.get(item.status, 0) + 1
        summary_parts = [f'已確認可送出 {confirmed_ready}', f'尚未確認 {unconfirmed_ready}']
        if counts.get(DONE):
            summary_parts.append(f'已送出 {counts[DONE]}')
        if counts.get(FILL_PENDING) or counts.get(FAILED):
            summary_parts.append(f'異常／待確認 {counts.get(FILL_PENDING, 0) + counts.get(FAILED, 0)}')
        if counts.get(REVIEW):
            summary_parts.append(f'需人工判讀 {counts[REVIEW]}')
        self.fill_summary.setText(f'本期共 {len(self.fill_items)} 筆：' + '、'.join(summary_parts))

        ready = counts.get(READY, 0)
        self.buttons['send_all'].setEnabled(not self.busy and ready > 0)
        self.buttons['send_all'].setText(
            f'整批送出（已確認 {confirmed_ready}）' if confirmed_ready != ready else f'整批送出（{ready}）'
        )
        unsure = counts.get(FILL_PENDING, 0)
        self.buttons['verify_pending'].setEnabled(not self.busy and unsure > 0)
        self.buttons['verify_pending'].setText(f'核對待確認（{unsure}）')
        for key in ('fill_plan', 'fill_rescan'):
            self.buttons[key].setEnabled(not self.busy and bool(self.pairs))
        self.refresh_send_buttons()

    def sendable(self, items):
        return [i for i in items if i.status in (READY, FILL_PENDING, FAILED) and i.changes]

    def selected_fill_items(self):
        rows = sorted({index.row() for index in self.fill_table.selectionModel().selectedRows()}) \
            if self.fill_table.selectionModel() else []
        return [self.fill_visible[r] for r in rows if r < len(self.fill_visible)]

    def refresh_send_buttons(self):
        """② 送出：選取幾筆、這個構件可送出幾筆，顯示在按鈕上。"""
        picked = self.sendable(self.selected_fill_items())
        self.buttons['send_one'].setText(f'送出選取的項目（{len(picked)}）')
        self.buttons['send_one'].setEnabled(not self.busy and bool(picked))
        chosen = self.fill_component.currentData()
        ready = [i for i in self.fill_visible if i.status == READY]
        self.buttons['send_component'].setText(f'送出此構件（{len(ready)}）' if chosen else '送出此構件')
        self.buttons['send_component'].setEnabled(not self.busy and chosen is not None and bool(ready))

    def open_fill_item(self, row, _col=0):
        """② 送出清單雙擊：回到 ① 那一筆修改。"""
        if 0 <= row < len(self.fill_visible):
            self.index = self.pairs.index(self.fill_visible[row].pair)
            self.show_card()

    def refresh_send_button(self):
        """① 不再有送出按鈕（送出都在 ② 送出資料）；保留給舊呼叫點。"""

    def send_current(self):
        """① 送出這一筆（下方工作區顯示的那一筆）。"""
        self.save_pending_edit()
        item = self.fill_item_for(self.pairs[self.index]) if 0 <= self.index < len(self.pairs) else None
        if item is None or item.status not in (READY, FILL_PENDING, FAILED) or not item.changes:
            QMessageBox.information(self, '送出這一筆', f'這筆是「{item.status if item else "只有前期"}」，沒有要送出的變更。')
            return
        self.run_fill([item])

    def confirm_fill(self, items):
        """送出前確認（會修改網站資料）。"""
        lines = '\n'.join(f'・{i.pair.current.component} {i.pair.current.label}（ID {i.method_id}）：{i.describe()}'
                          for i in items[:8])
        more = f'\n…另 {len(items) - 8} 筆' if len(items) > 8 else ''
        answer = QMessageBox.question(self, '填寫網站', f'將填寫並送出 {len(items)} 筆到網站：\n{lines}{more}\n\n'
                                      '每筆送出後會重新開啟核對。確定開始？')
        return answer == QMessageBox.StandardButton.Yes

    def keep_current(self, pair):
        if pair is None or pair.current is None:
            return
        on = pair.key not in self.review.kept
        self.review.keep(pair, on)
        self.review.save(self.review_file)
        self.log(('確認維持現值：' if on else '取消確認維持現值：') + f'{pair.current.component} {pair.current.remark.strip()}')
        if self.card.pair is pair:
            self.card.edit_status.setText('已確認維持網站現值' if on else '已取消確認')
        self.build_fill_plan()
        self.refresh_fill_status()

    def rescan_current(self):
        """填寫後重新掃描本期（前期沿用上次的掃描檔），更新配對、審查與填寫清單。"""
        if self.busy or not self.current_main:
            return False
        priors = self.prior_files(self.review.bridge)
        if not priors:
            self.log('找不到前期掃描檔，請改用「開始」重新掃描')
            return False
        prior = json.loads(priors[-1].read_text(encoding='utf-8'))
        self.stop_requested = False
        self.set_busy(True)
        try:
            self.log('重新掃描本期（前期沿用上次掃描）')
            html = self.fetcher.get(self.current_main)
            current = scan_inspection(html, self.fetcher, progress=self.progress, stopped=lambda: self.stop_requested)
        except Stopped as error:
            self.log(str(error))
            return False
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'重新掃描中斷：{error}')
            return False
        finally:
            self.set_busy(False)
        self.save_json(current.header, '檢測', current.to_dict())
        failed = [r for r in current.rows if not r.ok]
        for row in failed:
            self.log(f'核對異常：{row.component} {row.label}：{row.check}')
        index_key = self.pairs[self.index].key if 0 <= self.index < len(self.pairs) else None
        self.load_pairs(prior, current.to_dict())
        for pair in self.pairs:                        # 已填進網站的修改不再算「已修改」
            if self.review.edit_of(pair):
                self.review.set_edit(pair, self.review.edit_of(pair))
        self.review.save(self.review_file)
        self.refresh_table()
        self.update_summary()
        self.index = next((i for i, p in enumerate(self.pairs) if p.key == index_key), -1)
        self.tabs.setCurrentWidget(self.fill_tab)
        self.build_fill_plan()
        self.log(f'重新掃描完成：核對異常 {len(failed)} 列')
        return True

    def fill_selected(self):
        """送出表格中選取的項目（可多選）；已完成等沒有變更的略過。"""
        chosen = self.selected_fill_items()
        if not chosen:
            QMessageBox.information(self, '送出', '請先在表格選取要送出的項目（可多選：Ctrl／Shift＋點選）。')
            return
        items = self.sendable(chosen)
        if not items:
            QMessageBox.information(self, '送出', '選取的項目都是「已完成」或沒有要填寫的變更。')
            return
        if len(items) < len(chosen):
            self.log(f'送出選取的項目：{len(chosen) - len(items)} 筆已完成或沒有變更，略過')
        items = self.only_confirmed(items, '送出選取的項目')
        if items:
            self.run_fill(items)

    def fill_component_items(self):
        """依構件送出：目前選的構件全部「可送出」的項目。"""
        chosen = self.fill_component.currentData()
        if chosen is None:
            QMessageBox.information(self, '送出', '請先在「構件」選一個構件。')
            return
        items = self.only_confirmed([i for i in self.fill_items if i.status == READY and i.pair.current.component == chosen],
                                    '送出此構件')
        if items:
            self.run_fill(items)

    def verify_pending(self):
        """核對待確認（方案 C）：只重新讀網站，不送出。已寫入 → 已完成；沒寫入 → 可再送出；其他維持待確認。"""
        items = [i for i in self.fill_items if i.status == FILL_PENDING]
        if self.busy or not items:
            return
        if self.filler is None:
            self.filler = SiteFiller(self.profile, self, delay_ms=self.fetcher.delay_ms, rewrite=self.fetcher.rewrite)
            self.watch_loading(self.filler.page, '填寫')
        self.set_busy(True)
        results = {}
        try:
            for number, item in enumerate(items, 1):
                label = f'{item.pair.current.component} {item.pair.current.label}（ID {item.method_id}）'
                self.statusBar().showMessage(f'核對待確認 {number}／{len(items)}：{label}')
                try:
                    message = self.filler.verify(item, self.fill_log)
                except FillError as error:
                    message = str(error)
                    if error.network:
                        self.log(f'核對待確認：{label}：{message}；網路可能仍不穩，已停止')
                        break
                results[label] = message
                self.log(f'核對待確認：{label}：{message}')
        finally:
            self.set_busy(False)
            self.build_fill_plan()
        done = sum('已是預定值' in m for m in results.values())
        again = sum('可再送出' in m for m in results.values())
        summary = f'核對 {len(results)}／{len(items)} 筆：已完成 {done}、可再送出 {again}、仍待確認 {len(results) - done - again}'
        self.statusBar().showMessage(summary, 10000)
        still = {label: m for label, m in results.items() if '都不同' in m}
        if not still:
            QMessageBox.information(self, '核對待確認', summary + '\n\n「可再送出」的項目可以再按送出。')
            return
        detail = '\n'.join(f'・{label}：{m.split("（", 1)[-1].rstrip("）")}' for label, m in still.items())
        answer = QMessageBox.question(
            self, '核對待確認', f'{summary}\n\n仍待確認（網站內容與預定值不同）：\n{detail}\n\n'
            '已到網站人工確認內容正確，要標為「已完成」嗎？（以網站現值為準，不會再送出）')
        if answer == QMessageBox.StandardButton.Yes:
            self.confirm_pending_manually([i for i in items if i.status == FILL_PENDING])

    def confirm_pending_manually(self, items):
        """人工確認網站內容正確：待確認 → 已完成（不送出；橋名顏色、完成判斷都以此為準）。"""
        for item in items:
            self.fill_log.mark(item.key, DONE, item.target, '人工確認網站內容正確（以網站現值為準）')
            self.log(f'人工確認：{item.pair.current.component} {item.pair.current.label}（ID {item.method_id}）標為已完成')
        self.build_fill_plan()
        self.refresh_list_status()

    def fill_all(self):
        items = self.only_confirmed([i for i in self.fill_items if i.status == READY], '整批送出')
        if items:
            self.run_fill(items)

    def run_fill(self, items):
        """逐筆送出。送出期間可以從「歷史紀錄」開啟其他已掃描的橋繼續核對（送出用自己的清單與進度檔，
        不受切換影響）；掃描、另一批送出等需要網站的動作等這批完成。送出後不自動重新掃描（需要時按「重新掃描本期」）。"""
        if self.busy or not items or not self.confirm_fill(items):
            return
        if self.filler is None:
            self.filler = SiteFiller(self.profile, self, delay_ms=self.fetcher.delay_ms, rewrite=self.fetcher.rewrite)
            self.watch_loading(self.filler.page, '填寫')
        bridge, log, main_url = (self.review.bridge, self.review.current_date), self.fill_log, self.current_main
        self.sending = {'bridge': bridge[0], 'date': bridge[1], 'done': 0, 'total': len(items)}
        self.stop_requested = False
        self.set_busy(True)
        if hasattr(self, 'task_banner'):
            self.task_banner.start(
                f'📤 正在回填「{bridge[0]}」（共 {len(items)} 筆，期間可開啟其他橋核對）…',
                total=len(items), on_cancel=self.stop,
            )
        done = offline = 0
        try:
            for number, item in enumerate(items, 1):
                if self.stop_requested:
                    self.log(f'已停止填寫：完成 {done}／{len(items)} 筆')
                    break
                if offline >= NETWORK_FAILURES:         # 方案 B：連續連線失敗，判定網路中斷，整批暫停
                    message = (f'連續 {offline} 筆連線失敗（已各自重試），網路可能中斷，已暫停送出（完成 {done}／{len(items)} 筆）。'
                               '\n網路恢復後再按送出即可接續；有「待確認」的先按「核對待確認」。')
                    self.log(f'{bridge[0]} ' + message.replace('\n', ''))
                    QMessageBox.warning(self, '填寫網站', f'{bridge[0]}：{message}')
                    break
                label = f'{item.pair.current.component} {item.pair.current.label}（ID {item.method_id}）'
                here = self.same_bridge(bridge)
                self.statusBar().showMessage(f'{"" if here else bridge[0] + " "}送出中 {number}／{len(items)}：{label}')
                if hasattr(self, 'task_banner'):
                    self.task_banner.update_progress(
                        f'📤 {bridge[0]} 送出中 {number}／{len(items)}：{label}',
                        current=number - 1, total=len(items),
                    )
                try:
                    message = self.filler.fill(item, log)
                    done += 1
                    offline = 0
                    self.log(f'{bridge[0]} 填寫完成：{label}：{message}')
                except FillError as error:
                    offline = offline + 1 if error.network else 0
                    self.log(f'{bridge[0]} 填寫失敗：{label}：{error}')
                    if item.status == FILL_PENDING:          # 結果不明：整批停止，等人工確認
                        QMessageBox.warning(self, '填寫網站', f'{bridge[0]}：{label}\n{error}\n\n已停止後續填寫。')
                        break
                self.sending['done'] = done
                if hasattr(self, 'task_banner'):
                    self.task_banner.update_progress(
                        f'📤 {bridge[0]} 已完成 {done}／{len(items)} 筆',
                        current=number, total=len(items),
                    )
                if self.same_bridge(bridge):
                    self.refresh_fill_table()
        finally:
            if hasattr(self, 'task_banner'):
                self.task_banner.finish()
            retries = getattr(self.filler, 'retries', 0)
            if retries:
                self.log(f'{bridge[0]} 送出期間連線不穩，自動重新讀取 {retries} 次（只重試讀取，沒有重送）')
                self.filler.retries = 0
            self.sending = None
            self.set_busy(False)
            self.statusBar().showMessage(f'{bridge[0]} 送出結束：完成 {done}／{len(items)} 筆', 10000)
            self.build_fill_plan()                       # 目前開著的橋（不一定是送出的那座）依進度檔更新狀態
        if self.same_bridge(bridge):
            theme.show_toast(self, f'✓ 送出完成：{done}／{len(items)} 筆')
            if self.view.isVisibleTo(self) and main_url:
                self.view.open(main_url)                 # 左側重新載入本期主頁面，看得到最新結果
        else:
            self.log(f'{bridge[0]} 背景送出完成：{done}／{len(items)} 筆（開啟該橋即可看到結果）')

    def same_bridge(self, bridge):
        return (self.review.bridge, self.review.current_date) == tuple(bridge)

    def show_fill_changes_summary(self):
        """② 回填網站安全網：列出本次所有已送出（DONE）項目的欄位前後對照表（掃描原值 → 寫入新值），支援一鍵複製。"""
        from PySide6.QtWidgets import (
            QApplication, QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout,
        )
        from ..core.fill import NAMES as FILL_NAMES

        done_items = [i for i in getattr(self, 'fill_items', []) if i.status == DONE]
        if not done_items:
            QMessageBox.information(self, '已寫入變更對照', '目前尚未有已寫入網站的項目。')
            return
        rows = []
        for item in done_items:
            comp = component_label(item.pair)
            code = item.pair.current.code or '—'
            changed_fields = item.changes or list(item.target)
            for fk in changed_fields:
                old_v = str(item.site.get(fk, '') or '').strip()
                new_v = str(item.target.get(fk, '') or '').strip()
                if old_v == new_v:
                    continue
                rows.append((comp, code, FILL_NAMES.get(fk, fk), old_v or '（空）', new_v or '（空）', item.message or '已完成'))
        if not rows:
            QMessageBox.information(self, '已寫入變更對照', f'共 {len(done_items)} 筆標記已完成，且網站值皆與原值相同。')
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f'已寫入網站變更對照 — {self.review.bridge}（共 {len(rows)} 個欄位變更）')
        tbl = QTableWidget(len(rows), 6)
        tbl.setHorizontalHeaderLabels(('構件', '編號', '欄位', '掃描原值', '已寫入新值', '結果說明'))
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setAlternatingRowColors(True)
        tbl.verticalHeader().setVisible(False)
        hh = tbl.horizontalHeader()
        for ci in (0, 1, 2):
            hh.setSectionResizeMode(ci, QHeaderView.ResizeMode.ResizeToContents)
        for ci in (3, 4, 5):
            hh.setSectionResizeMode(ci, QHeaderView.ResizeMode.Stretch)
        for r_i, tup in enumerate(rows):
            for c_i, val in enumerate(tup):
                it = QTableWidgetItem(val)
                if c_i == 4:
                    it.setForeground(QColor('#00549e'))
                tbl.setItem(r_i, c_i, it)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.button(QDialogButtonBox.StandardButton.Close).setText('關閉')
        copy_btn = btns.addButton('複製對照清單', QDialogButtonBox.ButtonRole.ActionRole)

        def copy_all():
            txt = '\n'.join('\t'.join(r) for r in [('構件', '編號', '欄位', '掃描原值', '已寫入新值', '結果說明')] + rows)
            QApplication.clipboard().setText(txt)
            theme.show_toast(self, f'✓ 已複製 {len(rows)} 筆變更對照至剪貼簿', kind='info')

        copy_btn.clicked.connect(copy_all)
        btns.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(f'以下為本次已成功寫入 BMS2 網站的欄位前後對照（共 {len(done_items)} 筆缺失、{len(rows)} 個欄位變更）：'))
        lay.addWidget(tbl, 1)
        lay.addWidget(btns)
        dlg.resize(920, 480)
        dlg.exec()
