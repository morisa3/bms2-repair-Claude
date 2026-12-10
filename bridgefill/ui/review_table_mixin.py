"""① 核對缺失：配對調整、缺失清單、狀態篩選、步驟徽章與卡片導覽 Mixin。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from ..core.fill import DONE, FAILED, PENDING as FILL_PENDING, READY, REVIEW
from ..core.manual import apply_manual, candidates
from ..core.matching import defect_id
from ..core.review import ACCEPTED, CHANGED, PENDING, site_value
from . import theme
from .fetcher import FetchError
from .filler import OPINION_KEY
from .ui_constants import (
    CONFIRMED_SENDABLE, GOOD_UNABLE, NOTHING, OVERALL_COLORS, OVERALL_LABELS, SENDABLE, SEND_ISSUE, SENT, STEPS,
    TABLE_COLUMNS, TABLE_WIDTHS, TODO, component_label, fit_columns, open_photos, remark_lines, row_detail_url,
)


class ReviewTableMixin:
    def apply_review(self):
        """自動配對＋人工指定 → 目前的配對清單；同步審查結果並存檔。"""
        pairs = apply_manual(self.auto_pairs, self.review.links, self.review.splits)
        self.pairs = sorted(pairs, key=lambda p: (self.order.get(p.row, 9999), p.prior is None, p.current is None))
        self.review.sync(self.pairs)
        self.review.save(self.review_file)

    def relink(self):
        """改配對：列出候選（同一構件列 → 同構件其他列 → 其他構件未配對 → 已配給其他缺失），可一對多、可拆開。"""
        if not 0 <= self.index < len(self.pairs):
            return
        pair = self.pairs[self.index]
        chosen = self.choose_link(pair, candidates(self.pairs, pair))
        if chosen is None:
            return
        if chosen == 'split':
            self.review.split(self.pairs, pair)
            self.log(f'拆開配對：{(pair.prior.remark or "").strip()}／{(pair.current.remark or "").strip()}')
        elif pair.prior:
            self.review.link(self.pairs, defect_id(pair.prior), [defect_id(d) for d in chosen])
            self.log(f'人工配對：前期 {pair.prior.remark.strip()} → 本期 {len(chosen)} 筆')
        else:
            prior = chosen[0]
            existing = [defect_id(p.current) for p in self.pairs if p.prior is prior and p.current]
            self.review.link(self.pairs, defect_id(prior), existing + [defect_id(pair.current)])
            self.log(f'人工配對：前期 {prior.remark.strip()} → 本期 {pair.current.remark.strip()}')
        key = pair.key if pair.current else None
        self.apply_review()
        self.refresh_table()
        self.update_summary()
        # 停在剛處理的那一筆（以本期為準；只有前期時找它新的配對）
        target = next((i for i, p in enumerate(self.pairs) if key and p.key == key), None)
        if target is None and pair.prior:
            target = next((i for i, p in enumerate(self.pairs) if p.prior is pair.prior), None)
        self.index = target if target is not None else min(self.index, len(self.pairs) - 1)
        self.show_card()

    def choose_link(self, pair, options):
        """改配對對話框（v4.7 升級版：基準卡片＋關鍵字篩選＋預設隱藏已配對灰字＋5欄表格）。
        回傳：選取的缺失清單、'split'（拆開目前配對）或 None（取消）。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('改配對')
        anchor = pair.prior or pair.current
        many = pair.prior is not None
        side = '本期' if many else '前期'

        # 1. 頂部藍色基準卡片
        anchor_card = QFrame()
        anchor_card.setObjectName('AnchorCard')
        ac_lay = QVBoxLayout(anchor_card)
        ac_lay.setContentsMargins(12, 8, 12, 8)
        ac_lay.setSpacing(4)
        a_title = QLabel(
            f'<span style="background:#0067c0; color:#fff; padding:2px 8px; border-radius:4px; font-weight:bold;">'
            f'目前基準（{anchor.period}）</span>'
            f'　<b>{anchor.component} ｜ {anchor.label or "—"} ｜ DERU {"".join(anchor.deru)} ｜ '
            f'{anchor.remark.strip() or anchor.deterioration}</b>'
        )
        a_title.setWordWrap(True)
        tip = (
            '請勾選要對應的<b>本期缺失</b>（可勾多筆：一筆前期拆成多筆本期），完成後按右下藍色「✓ 確定配對」。'
            if many else
            '請從下方表格選擇要對應的<b>前期缺失</b>（雙擊該列或按右下藍色「✓ 確定配對」完成）；若要取消現有配對請按紅色「✕ 拆開目前配對」。'
        )
        a_tip = QLabel(tip)
        a_tip.setWordWrap(True)
        a_tip.setStyleSheet('color:#335070;')
        ac_lay.addWidget(a_title)
        ac_lay.addWidget(a_tip)

        # 2. 關鍵字篩選列 ＋ 是否顯示已配給其他缺失（預設隱藏灰字，畫面更乾淨）
        used_count = sum(1 for o in options if o.partner and not o.selected)
        search = QLineEdit()
        search.setPlaceholderText('篩選構件、編號或備註關鍵字（例：A2、沈陷、剝落）…')
        show_used = QCheckBox(f'顯示已配給其他缺失（{used_count} 筆，改選會拆開原配對）')
        show_used.setChecked(used_count == len(options))
        count_lbl = QLabel('')
        count_lbl.setStyleSheet('color:#00549e; font-weight:bold;')
        frow = QHBoxLayout()
        frow.addWidget(search, 1)
        frow.addWidget(show_used)
        frow.addWidget(count_lbl)

        # 3. 5 欄結構化表格（含分組標題列與狀態色標）
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(['構件', '編號／位置', 'DERU', '備註內容', '目前配對狀態'])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(False)
        table.setColumnWidth(0, 100)
        table.setColumnWidth(1, 130)
        table.setColumnWidth(2, 65)
        table.setColumnWidth(3, 350)
        table.horizontalHeader().setStretchLastSection(True)

        checked_ids = {id(o.defect) for o in options if o.selected}
        row_defects = {}

        def rebuild():
            table.blockSignals(True)
            table.clearSpans()
            table.setRowCount(0)
            row_defects.clear()
            kw = search.text().strip().lower()
            inc_used = show_used.isChecked()
            filtered = []
            for o in options:
                if o.partner and not o.selected and not inc_used:
                    continue
                d = o.defect
                hay = f'{d.component} {d.label} {"".join(d.deru)} {d.remark} {d.deterioration} {o.partner}'.lower()
                if kw and kw not in hay:
                    continue
                filtered.append(o)
            tier = None
            tier_counts = {}
            for o in filtered:
                tier_counts[o.tier] = tier_counts.get(o.tier, 0) + 1
            for o in filtered:
                if o.tier != tier:
                    tier = o.tier
                    r = table.rowCount()
                    table.insertRow(r)
                    head = QTableWidgetItem(f'  ▼ {o.tier_name}（{tier_counts[tier]} 筆）')
                    head.setFlags(Qt.ItemFlag.NoItemFlags)
                    f = head.font()
                    f.setBold(True)
                    head.setFont(f)
                    bg = '#e8f0fe' if tier == 0 else ('#eef7ee' if not o.partner else '#f3f4f6')
                    head.setBackground(QColor(bg))
                    head.setForeground(QColor('#1f4e78'))
                    table.setItem(r, 0, head)
                    table.setSpan(r, 0, 1, 5)
                d = o.defect
                r = table.rowCount()
                table.insertRow(r)
                row_defects[r] = d
                if o.selected:
                    st_text, st_col, bg_col = '● 目前配對', '#1b5e20', '#e7f6ea'
                elif o.partner:
                    st_text, st_col, bg_col = f'已配給：{o.partner}', '#777777', '#f7f8fa'
                else:
                    st_text, st_col, bg_col = '未配對', '#00549e', '#ffffff'
                vals = (d.component, d.label or '—', ''.join(d.deru), d.remark.strip() or d.deterioration, st_text)
                for c, val in enumerate(vals):
                    it = QTableWidgetItem(val)
                    it.setBackground(QColor(bg_col))
                    if c == 0 and many:
                        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        it.setCheckState(Qt.CheckState.Checked if id(d) in checked_ids else Qt.CheckState.Unchecked)
                    if c == 4:
                        it.setForeground(QColor(st_col))
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                    elif o.partner and not o.selected:
                        it.setForeground(QColor('#777777'))
                    table.setItem(r, c, it)
            table.resizeRowsToContents()
            table.blockSignals(False)
            count_lbl.setText(f'顯示 {len(filtered)} 筆候選')

        def on_item_changed(it):
            if not many or it.column() != 0:
                return
            d = row_defects.get(it.row())
            if d is None:
                return
            if it.checkState() == Qt.CheckState.Checked:
                checked_ids.add(id(d))
            else:
                checked_ids.discard(id(d))

        def on_dbl_click(row, _col):
            if not many and row in row_defects:
                dialog.accept()

        search.textChanged.connect(rebuild)
        show_used.toggled.connect(rebuild)
        table.itemChanged.connect(on_item_changed)
        table.cellDoubleClicked.connect(on_dbl_click)

        # 4. 醒目底部按鈕
        split_btn = QPushButton('✕ 拆開目前配對')
        theme.danger(split_btn)
        split_btn.setEnabled(bool(pair.prior and pair.current))
        cancel_btn = QPushButton('取消')
        ok_btn = QPushButton('✓ 確定配對')
        theme.primary(ok_btn)
        result = {}
        ok_btn.clicked.connect(dialog.accept)
        split_btn.clicked.connect(lambda: (result.setdefault('split', True), dialog.accept()))
        cancel_btn.clicked.connect(dialog.reject)
        brow = QHBoxLayout()
        brow.addWidget(split_btn)
        brow.addStretch()
        brow.addWidget(cancel_btn)
        brow.addWidget(ok_btn)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)
        layout.addWidget(anchor_card)
        layout.addLayout(frow)
        layout.addWidget(table, 1)
        layout.addLayout(brow)
        dialog.resize(920, 560)
        rebuild()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        if result.get('split'):
            return 'split'
        if many:
            chosen = [o.defect for o in options if id(o.defect) in checked_ids]
        else:
            d = row_defects.get(table.currentRow())
            chosen = [d] if d is not None else []
        if not chosen:
            QMessageBox.information(self, '改配對', f'沒有選取{side}缺失；要取消配對請按「✕ 拆開目前配對」。')
            return None
        return chosen

    def overall(self, pair):
        """合併狀態（審查＋填寫）與說明。"""
        decision = self.review.decision(pair)
        fill = self.fill_item_for(pair) if pair.current is not None else None
        if decision.status == PENDING:
            return TODO, '待審查：' + ('；'.join(pair.reasons) or pair.kind)
        if not decision.at:
            # 程式高信心自動判定、且可直接填寫：放在「可送出」（未確認），看過後可按「確認全部」一次確認
            if decision.status == ACCEPTED and fill is not None and fill.status == READY:
                return SENDABLE, f'程式高信心判定「{decision.kind}」（未確認）：{fill.reason}'
            return TODO, f'待確認：程式判定「{decision.kind}」' + (f'；{fill.reason}' if fill else '')
        if fill is None:
            return NOTHING, '只有前期，網站上沒有這筆'
        if fill.status == REVIEW:
            return TODO, '填寫需確認：' + fill.reason
        if fill.status == READY:
            return SENDABLE, fill.reason
        if fill.status == DONE:
            return SENT, fill.message
        if fill.status in (FILL_PENDING, FAILED):
            return SEND_ISSUE, f'{fill.status}：{fill.message}'
        return NOTHING, fill.reason

    def confirmed(self, pair):
        """已按「確認並下一筆」或「確認全部」。"""
        return bool(self.review.decision(pair).at)

    def unconfirmed_sendable(self):
        return [p for p in self.pairs if not self.confirmed(p) and self.overall(p)[0] == SENDABLE]

    def confirm_all(self, ask=True):
        """可送出中程式高信心判定、尚未確認的：一次全部確認（判定不變，本期欄的值即送出的值）。"""
        pairs = self.unconfirmed_sendable()
        if not pairs:
            return 0
        if ask and QMessageBox.question(self, '確認全部', f'將確認「可送出」中 {len(pairs)} 筆程式高信心判定（判定與將填寫的值不變）。'
                                        '\n確認後即可在「② 送出資料」送出。確定？') != QMessageBox.StandardButton.Yes:
            return 0
        for pair in pairs:
            self.review.decide(pair, self.review.decision(pair).kind, self.review.decision(pair).note)
        self.review.save(self.review_file)
        self.log(f'確認全部：{len(pairs)} 筆程式高信心判定')
        self.refresh_table()
        self.update_summary()
        if 0 <= self.index < len(self.pairs):
            self.show_card(select=False)
        theme.show_toast(self, f'✓ 已確認全部 {len(pairs)} 筆可送出項目')
        return len(pairs)

    def only_confirmed(self, items, title):
        """送出前排除尚未確認的項目（提示到 ① 確認）。"""
        ready = [i for i in items if self.confirmed(i.pair)]
        skipped = len(items) - len(ready)
        if skipped:
            self.log(f'{title}：{skipped} 筆尚未確認，未列入送出')
            if not ready:
                QMessageBox.information(self, title, f'這 {skipped} 筆尚未確認。請到「① 核對與修改」的「可送出」按「確認全部」'
                                        '，或逐筆按「確認並下一筆」後再送出。')
        return ready

    def set_overall_filter(self, key):
        self.overall_filter = key
        self.refresh_table()

    def update_summary(self):
        if not self.pairs:
            return
        counts = {}
        unconfirmed = 0
        for pair in self.pairs:
            status = self.overall(pair)[0]
            counts[status] = counts.get(status, 0) + 1
            if status == SENDABLE and not self.confirmed(pair):
                unconfirmed += 1
        confirmed_send = counts.get(SENDABLE, 0) - unconfirmed
        parts = [
            f"{OVERALL_LABELS[TODO]} {counts.get(TODO, 0)}",
            f"{OVERALL_LABELS[SENDABLE]} {unconfirmed}",
            f"{OVERALL_LABELS[CONFIRMED_SENDABLE]} {confirmed_send}",
            f"{OVERALL_LABELS[SENT]} {counts.get(SENT, 0)}",
            f"{OVERALL_LABELS[SEND_ISSUE]} {counts.get(SEND_ISSUE, 0)}",
            f"{OVERALL_LABELS[NOTHING]} {counts.get(NOTHING, 0)}",
        ]
        self.summary.setText(f'{self.review.bridge}　本期 {self.review.current_date}／前期 {self.review.prior_date}　'
                             f'共 {len(self.pairs)} 組：' + '、'.join(parts)
                             + f'；已修改 {sum(1 for p in self.pairs if self.review.edit_of(p))}。審查與修改自動存檔。')

    def matches_filter(self, pair):
        chosen = self.filter.currentText()
        decision = self.review.decision(pair)
        if chosen == '全部':
            return True
        if chosen in (PENDING, CHANGED):
            return decision.status == chosen
        if chosen == '需確認':
            return pair.confidence == '需確認'
        if chosen == '填寫需確認':
            fill = self.fill_item_for(pair) if pair.current is not None else None
            return bool(fill and fill.status == REVIEW)
        if chosen == '已修改':
            return bool(self.review.edit_of(pair))
        if chosen == '人工配對':
            return pair.manual
        if chosen == '位置變更':
            return pair.moved or any('位置變更' in r for r in pair.reasons)
        return decision.kind == chosen

    def refresh_table(self, *_):
        """① 缺失清單：依狀態膠囊與進階篩選列出；選「良好／無法檢測照片」時顯示本期良好／無法檢測構件供單獨管理照片。"""
        statuses = {id(p): self.overall(p) for p in self.pairs}
        counts = {}
        unconfirmed_send = 0
        confirmed_send = 0
        for p in self.pairs:
            status = statuses[id(p)][0]
            counts[status] = counts.get(status, 0) + 1
            if status == SENDABLE:
                if self.confirmed(p):
                    confirmed_send += 1
                else:
                    unconfirmed_send += 1
        good_rows = getattr(self, 'good_unable_rows', []) or []
        pill_counts = {
            TODO: counts.get(TODO, 0),
            SENDABLE: unconfirmed_send,
            CONFIRMED_SENDABLE: confirmed_send,
            SENT: counts.get(SENT, 0),
            SEND_ISSUE: counts.get(SEND_ISSUE, 0),
            NOTHING: counts.get(NOTHING, 0),
            '全部': len(self.pairs),
            GOOD_UNABLE: len(good_rows),
        }
        for key, button in self.status_buttons.items():
            number = pill_counts.get(key, 0)
            label = OVERALL_LABELS.get(key, key)
            button.setText(f'{label} {number}')
            button.setChecked(key == self.overall_filter)
            color = theme.adapt_bg(OVERALL_COLORS.get(key, '#f3f5f8'))
            border = '#6aa6bd' if key == GOOD_UNABLE else ('#70b883' if key == CONFIRMED_SENDABLE else theme.tokens()['border_strong'])
            fg = theme.adapt_fg('#0b536b' if key == GOOD_UNABLE else ('#1b5e20' if key == CONFIRMED_SENDABLE else '#1f2328'))
            checked_bd = theme.tokens()['accent']
            checked_fg = theme.tokens()['accent_fg']
            button._skip_retheme = True
            button.setStyleSheet(
                f'QPushButton{{background:{color}; border:1px solid {border}; border-radius:13px;'
                f' padding:3px 10px; font-weight:bold; font-size:9pt; color:{fg};}}'
                f' QPushButton:checked{{border:2px solid {checked_bd}; color:{checked_fg};}}'
            )
        self._update_next_step_banner(counts, unconfirmed_send)

        self.table.blockSignals(True)
        if self.overall_filter == GOOD_UNABLE:
            # 獨立照片管理檢視：僅列本期良好／無法檢測構件，不參與送出判斷
            self.visible = []
            self.table.setHorizontalHeaderLabels(('構件', '編號／位置', 'DERU', '本期狀態', '明細／照片數', '備註', '操作提示'))
            self.table.setRowCount(len(good_rows))
            for r_idx, row_data in enumerate(good_rows):
                cnt = row_data.get('expected')
                cnt_txt = f'詳細資料({cnt})' if cnt is not None else '詳細資料'
                vals = (
                    str(row_data.get('component', '') or ''),
                    str(row_data.get('label', '') or '—'),
                    str(row_data.get('deru', '') or '—'),
                    str(row_data.get('status', '') or ''),
                    cnt_txt,
                    str(row_data.get('check', '') or ''),
                    '點選此列即在左側開啟網站頁管理照片（不影響送出）',
                )
                bg = theme.adapt_bg('#e8f4f8' if row_data.get('status') == '良好' else '#f3f0fa')
                if theme.is_dark():
                    bg = '#153243' if row_data.get('status') == '良好' else '#2a2040'
                for col, value in enumerate(vals):
                    item = QTableWidgetItem(value)
                    item.setBackground(QColor(bg))
                    item.setForeground(QColor(theme.tokens()['text']))
                    item.setToolTip(f'{vals[0]} {vals[1]}｜{vals[3]}｜點選開啟網站頁面處理照片')
                    self.table.setItem(r_idx, col, item)
            self.table.blockSignals(False)
            self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().lineSpacing() + 14)
            fit_columns(self.table, TABLE_WIDTHS)
        else:
            self.table.setHorizontalHeaderLabels(TABLE_COLUMNS)
            def _matches_pill(p):
                st = statuses[id(p)][0]
                if self.overall_filter == '全部':
                    return True
                if self.overall_filter == SENDABLE:
                    return st == SENDABLE and not self.confirmed(p)
                if self.overall_filter == CONFIRMED_SENDABLE:
                    return st == SENDABLE and self.confirmed(p)
                return st == self.overall_filter

            self.visible = [p for p in self.pairs if self.matches_filter(p) and _matches_pill(p)]
            self.table.setRowCount(len(self.visible))
            for row, pair in enumerate(self.visible):
                decision = self.review.decision(pair)
                kind = decision.kind if decision.kind == pair.kind else f'{decision.kind}（原：{pair.kind}）'
                if not decision.at and decision.status != PENDING:
                    kind += '（未確認）'
                edits = self.review.edit_of(pair)
                remark = self.review.value(pair, 'remark') if pair.current else '—'
                status, detail = statuses[id(pair)]
                values = (component_label(pair) + (' ✎' if edits else ''), pair.code or '—',
                          remark_lines(pair.prior.remark) if pair.prior else '—',
                          ('✎ ' if 'remark' in edits else '') + remark_lines(remark), kind, pair.confidence, detail)
                color = theme.adapt_bg(OVERALL_COLORS.get(CONFIRMED_SENDABLE if (status == SENDABLE and self.confirmed(pair)) else status))
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if color:
                        item.setBackground(QColor(color))
                    item.setForeground(QColor(theme.tokens()['text']))
                    item.setToolTip(f'{status}：{detail}' if col == 0 else f'{status}\n{value}')
                    self.table.setItem(row, col, item)
            current = self.pairs[self.index] if 0 <= self.index < len(self.pairs) else None
            if current in self.visible:
                self.table.setCurrentCell(self.visible.index(current), 0)
            self.table.blockSignals(False)
            self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().lineSpacing() * 2 + 10)  # 依實際字型
            fit_columns(self.table, TABLE_WIDTHS)
        waiting = len(self.unconfirmed_sendable())
        self.confirm_all_button.setText(f'確認全部（{waiting}）')
        self.confirm_all_button.setEnabled(waiting > 0 and not self.busy)
        if getattr(self, 'check_stack', None) is not None:
            self.check_stack.setCurrentIndex(1 if (self.pairs or good_rows) else 0)
        self.refresh_send_button()
        self.update_step_badges(counts)

    def _shortcut_accept_next(self):
        if self.tabs.currentWidget() is self.check_page and self.pairs and not self.busy and 0 <= self.index < len(self.pairs):
            self.card.accept_button.click()

    def _shortcut_prev(self):
        if self.tabs.currentWidget() is self.check_page and self.pairs and not self.busy:
            self.move(-1)

    def _shortcut_toggle_edit(self):
        if self.tabs.currentWidget() is self.check_page and self.pairs and not self.busy and 0 <= self.index < len(self.pairs):
            if self.card.edit_toggle.isEnabled():
                self.card.edit_toggle.toggle()

    def _shortcut_save_accept_next(self):
        """修改模式下按 Ctrl+Enter：自動儲存目前修改並直接確認跳下一筆。"""
        if self.tabs.currentWidget() is self.check_page and self.pairs and not self.busy and 0 <= self.index < len(self.pairs):
            if self.card.edit_toggle.isChecked():
                self.card.save_clicked()
            self.card.accept_button.click()

    def _shortcut_open_photos(self):
        """Alt+←：快速開啟目前這筆的缺失照片。"""
        if self.tabs.currentWidget() is self.check_page and self.pairs and not self.busy and 0 <= self.index < len(self.pairs):
            self.card.open_clicked()

    def _update_next_step_banner(self, counts, unconfirmed_send=None):
        banner = getattr(self, 'next_step_banner', None)
        if banner is None:
            return
        if not self.pairs:
            banner.hide()
            return
        todo = counts.get(TODO, 0)
        sendable = counts.get(SENDABLE, 0)
        issue = counts.get(SEND_ISSUE, 0)
        if unconfirmed_send is None:
            unconfirmed_send = len(self.unconfirmed_sendable())
        skipped = getattr(self.review, 'skipped', {}) or {}
        if 'fix' in skipped:
            banner.setObjectName('NextBanner')
            theme._repolish(banner)
            self.next_step_label.setStyleSheet('color:#1b5e20; font-weight:bold; border:none;')
            self.next_step_label.setText('✓ 已認可 ①② 完成！可直接前往 ③ 填寫意見或 ⑤ 匯出比對。')
            self.next_step_btn.setText('前往 ③ 填寫意見 →')
            self._next_step_action = ('tab', self.opinion_tab)
            banner.show()
        elif todo == 0 and unconfirmed_send > 0:
            # #2 防誤解：尚有未確認的程式建議（新增／沿用劣化），改顯示橘色提醒條，不顯示綠色已完成！
            banner.setObjectName('WarnBanner')
            theme._repolish(banner)
            self.next_step_label.setStyleSheet('color:#8a4500; font-weight:bold; border:none;')
            self.next_step_label.setText(
                f'⚠ 尚有 {unconfirmed_send} 筆「程式建議（新增／沿用）」尚未人工確認！'
                '請快速檢視照片與內容後按「確認並下一筆」或「確認全部」。'
            )
            if self.overall_filter == SENDABLE:
                self.next_step_btn.setText(f'✓ 確認全部 ({unconfirmed_send})')
                self._next_step_action = ('confirm_all', None)
            else:
                self.next_step_btn.setText(f'檢視程式建議 ({unconfirmed_send}) →')
                self._next_step_action = ('filter', SENDABLE)
            banner.show()
        elif todo == 0 and issue == 0 and sendable > 0:
            banner.setObjectName('NextBanner')
            theme._repolish(banner)
            self.next_step_label.setStyleSheet('color:#1b5e20; font-weight:bold; border:none;')
            self.next_step_label.setText(f'✓ 本橋缺失已全部確認完成（共 {sendable} 筆可回填）！接下來請直接送出修改至網站。')
            self.next_step_btn.setText('前往 ② 回填網站 →')
            self._next_step_action = ('tab', self.fill_tab)
            banner.show()
        elif todo == 0 and issue == 0 and sendable == 0:
            banner.setObjectName('NextBanner')
            theme._repolish(banner)
            self.next_step_label.setStyleSheet('color:#1b5e20; font-weight:bold; border:none;')
            self.next_step_label.setText('✓ 本橋缺失已全部處理完畢（無待回填項目）！可直接前往 ③ 填寫意見。')
            self.next_step_btn.setText('前往 ③ 填寫意見 →')
            self._next_step_action = ('tab', self.opinion_tab)
            banner.show()
        else:
            banner.hide()

    def _jump_next_step(self):
        kind, target = getattr(self, '_next_step_action', ('tab', self.fill_tab))
        if kind == 'confirm_all':
            self.confirm_all()
        elif kind == 'filter':
            self.set_overall_filter(target)
        else:
            self.tabs.setCurrentWidget(target or self.fill_tab)

    def update_photo_badge(self):
        """更新「④ 基本照片」分頁徽章：依 Slot.status（已上傳／網站已有）計數，未掃描直接選橋也即時生效。"""
        if not getattr(self, 'tabs', None):
            return
        plan = getattr(getattr(self, 'photo_panel', None), 'plan', None)
        slots = getattr(plan, 'slots', None) or []
        done_photos = sum(
            1 for s in slots
            if str(getattr(s, 'status', '') or '').startswith(('已上傳', '網站已有'))
        )
        if slots and (getattr(self, 'photo_bridge', None) is not None or done_photos > 0):
            self.tabs.setTabText(
                3,
                f'{STEPS[3]} ✓' if done_photos >= len(slots) else f'{STEPS[3]} ({done_photos}/{len(slots)})',
            )
        else:
            self.tabs.setTabText(3, STEPS[3])

    def update_step_badges(self, counts=None):
        """依目前進度更新分頁標籤上的完成徽章（✓／剩餘筆數；1080p 精簡使用「✓認可」不截斷分頁）。"""
        if not getattr(self, 'tabs', None):
            return
        if not self.pairs:
            for idx, title in enumerate(STEPS):
                if idx != 3:
                    self.tabs.setTabText(idx, title)
            self.update_photo_badge()
            if hasattr(self, 'export_skip_banner'):
                self.export_skip_banner.hide()
            return
        if counts is None:
            counts = {}
            for pair in self.pairs:
                st = self.overall(pair)[0]
                counts[st] = counts.get(st, 0) + 1
        todo = counts.get(TODO, 0)
        unconfirmed = len(self.unconfirmed_sendable())
        sendable = counts.get(SENDABLE, 0)
        sent = counts.get(SENT, 0)
        issue = counts.get(SEND_ISSUE, 0)
        skipped = getattr(self.review, 'skipped', {}) or {}
        self.refresh_skip_buttons()
        if 'fix' in skipped:                                   # 人工認可已完成（跳過①②）
            self.tabs.setTabText(0, f'{STEPS[0]} ✓認可')
            self.tabs.setTabText(1, f'{STEPS[1]} ✓認可')
        else:
            need_check = todo + unconfirmed
            self.tabs.setTabText(0, f'{STEPS[0]} ✓' if need_check == 0 else f'{STEPS[0]} ({need_check})')
        if 'fix' in skipped:
            pass
        elif issue:
            self.tabs.setTabText(1, f'{STEPS[1]} (⚠{issue})')
        elif sendable:
            self.tabs.setTabText(1, f'{STEPS[1]} ({sendable})')
        elif sent or todo == 0:
            self.tabs.setTabText(1, f'{STEPS[1]} ✓')
        else:
            self.tabs.setTabText(1, STEPS[1])
        opinion_done = bool(self.fill_log and self.fill_log.get(OPINION_KEY).get('status') == DONE) or bool(
            str(self.current_header.get('檢測員意見', '') or '').strip())
        self.tabs.setTabText(2, f'{STEPS[2]} ✓認可' if 'opinion' in skipped and not opinion_done else
                             (f'{STEPS[2]} ✓' if opinion_done else STEPS[2]))
        self.update_photo_badge()
        if hasattr(self, 'export_skip_banner'):
            self.export_skip_banner.setVisible('fix' in skipped)

    def open_good_unable_row(self, row_index):
        """開啟本期「良好／無法檢測」構件的最終照片編輯頁（第二級 edit_damage，自動捲到照片區；不影響送出）。
        先由第一級 der_list 唯讀解析出第二級編輯頁網址（並快取），解析不到時才退回顯示第一級明細清單。"""
        from ..site.pages import extract_detail_edit_urls
        rows = getattr(self, 'good_unable_rows', []) or []
        if not 0 <= row_index < len(rows):
            return
        row_data = rows[row_index]
        detail_url = row_detail_url(row_data)
        if not detail_url:
            QMessageBox.information(self, '良好／無法檢測照片', '這筆構件缺少詳細資料連結，請先重新掃描本期。')
            return
        label = f"{row_data.get('component', '')} {row_data.get('label', '')}".strip()
        status = row_data.get('status', '')
        self.set_sites(prior=False, current=True, open_default=False)

        edit_urls = row_data.get('_edit_urls')
        if edit_urls is None:
            # 若掃描檔本身已含 der_id，直接組出第二級 edit_damage 網址；否則唯讀讀取一次 der_list 解析
            direct = []
            iid = (row_data.get('keys') or {}).get('inspect_id', '')
            for d in row_data.get('defects') or ():
                did = d.get('der_id', '')
                if did and iid:
                    direct.append(f'https://bms2.iot.gov.tw/bms3/inspect/damage/edit_damage/der_id,{did}/inspect_id,{iid}/_popup,1/')
            if direct:
                edit_urls = direct
            elif not self.busy:
                try:
                    html = self.fetcher.get(detail_url)
                    edit_urls = extract_detail_edit_urls(html, detail_url)
                except (FetchError, PermissionError, ValueError) as error:
                    self.log(f'讀取「{status}」構件明細頁失敗（改開明細清單）：{label}（{error}）')
                    edit_urls = []
            else:
                edit_urls = []
            row_data['_edit_urls'] = edit_urls

        if edit_urls:
            open_photos(self.view, edit_urls[0])
            extra = f'（共 {len(edit_urls)} 筆，先開第 1 筆）' if len(edit_urls) > 1 else ''
            self.log(f'開啟「{status}」構件照片編輯頁：{label}{extra}')
            theme.show_toast(self, f'✓ 已開啟 {label}（{status}）照片編輯頁{extra}', kind='info', ms=3000)
        else:
            self.view.leave_to(detail_url)
            self.log(f'「{status}」構件明細頁查無編輯連結，改開第一級清單：{label}')
            theme.show_toast(self, f'此構件明細頁尚無可編輯紀錄，已開啟 {label} 明細清單', kind='warn', ms=3200)

    def select_row(self, row):
        """點選清單的一筆：一般缺失在下方工作區顯示；「良好／無法檢測照片」模式直接開啟左側網站頁。"""
        if self.overall_filter == GOOD_UNABLE:
            self.open_good_unable_row(row)
            return
        if 0 <= row < len(self.visible):
            pair = self.visible[row]
            if self.card.pair is not pair:
                self.save_pending_edit()
            self.index = self.pairs.index(pair)
            self.show_card(select=False)

    def open_card(self, row):
        if 0 <= row < len(self.visible):
            self.index = self.pairs.index(self.visible[row])
            self.show_card()

    def show_card(self, select=True):
        if not 0 <= self.index < len(self.pairs):
            return
        pair = self.pairs[self.index]
        self.card.show_pair(pair, self.review.decision(pair), f'第 {self.index + 1}／{len(self.pairs)} 組',
                            self.review.edit_of(pair), self.planned_values(pair))
        self.card.set_fill_status(self.fill_item_for(pair))
        self.tabs.setCurrentWidget(self.check_page)
        if self.card.auto_current and pair is not self.auto_opened:     # 自動開啟：依勾選的期別開（這筆沒有的期別略過）
            self.auto_opened = pair
            choice = self.card.photo_choice(pair)
            if choice:
                self.show_photos(choice)
        if select and pair in self.visible:
            self.table.blockSignals(True)
            self.table.setCurrentCell(self.visible.index(pair), 0)
            self.table.blockSignals(False)
        self.refresh_send_button()

    def save_pending_edit(self):
        """修改後欄位有未儲存的變更：確認或換筆前自動儲存，不會默默丟掉。"""
        if self.card.dirty() and 0 <= self.index < len(self.pairs) and self.card.pair is self.pairs[self.index]:
            self.save_edit(self.card.values())
            self.log('已自動儲存修改後欄位')
            return True
        return False

    def planned_values(self, pair):
        """這一筆將填寫的值：可填寫者為填寫清單的預定值；需確認者為網站現值＋程式能判斷的部分（工作區直接顯示）。"""
        item = self.fill_item_for(pair) if pair.current is not None else None
        if item is None:
            return None
        if item.status == REVIEW:
            return {**item.site, **{k: v for k, v in (item.proposal or {}).items() if str(v or '').strip()}}
        return dict(item.target)

    def confirm_values(self, pair):
        """確認並下一筆：工作區本期欄的值就是確認的結果——與程式預定值相同不必另存；與網站相同即維持現值。"""
        if pair.current is None or self.card.pair is not pair:
            return
        values = self.card.values()
        item = self.fill_item_for(pair)
        site = {k: site_value(pair.current, k) for k in values}
        if values == site:
            if self.review.edit_of(pair) or (item is not None and item.changes):
                self.review.set_edit(pair, values, manual=True)   # 確認維持網站值（不套用規則）
            self.review.keep(pair, True)
        elif item is None or item.status == REVIEW or values != {k: item.target.get(k, '') for k in values}:
            self.review.set_edit(pair, values, manual=True)       # 人工修改：送出時以人工為準
            self.review.keep(pair, False)
        self.build_fill_plan()

    def decide(self, kind, note):
        if not 0 <= self.index < len(self.pairs):
            return
        pair = self.pairs[self.index]
        self.confirm_values(pair)
        decision = self.review.decide(pair, kind, note)
        self.review.save(self.review_file)
        self.log(f'審查：{(pair.current or pair.prior).component} {kind}（{decision.status}）')
        self.refresh_table()
        self.update_summary()
        self.move(1)

    def needs_attention(self, pair):
        """還要處理的：待處理，或「可送出」中尚未確認的（程式高信心判定）。"""
        status = self.overall(pair)[0]
        return status == TODO or (status == SENDABLE and not self.confirmed(pair))

    def move(self, step):
        """移到上／下一筆。勾「只在待處理之間移動」時，只在還要處理的項目之間移動：
        目前篩選是「可送出」→ 可送出中未確認的；「待處理」→ 待處理；其他 → 兩者都算。到底會從頭找；全部處理完提示。"""
        if not self.pairs:
            return
        self.save_pending_edit()
        pending_only = self.card.pending_only.isChecked()
        scope = self.overall_filter

        def wanted(i):
            if not pending_only:
                return True
            pair = self.pairs[i]
            if not self.needs_attention(pair):
                return False
            return scope not in (TODO, SENDABLE) or self.overall(pair)[0] == scope
        index = self.index + step
        while 0 <= index < len(self.pairs):
            if wanted(index):
                self.index = index
                self.show_card()
                return
            index += step
        if pending_only:
            rest = [i for i in range(len(self.pairs)) if wanted(i)]
            if rest:
                self.index = rest[0] if step > 0 else rest[-1]
                self.show_card()
                return
        if step > 0:
            if scope == SENDABLE and not self.unconfirmed_sendable():
                message = '可送出全部確認完成，可以到「② 送出資料」送出'
            elif not any(self.needs_attention(p) for p in self.pairs):
                message = '待處理與可送出全部確認完成，可以到「② 送出資料」送出'
            elif scope == TODO and not any(self.overall(p)[0] == TODO for p in self.pairs):
                message = '待處理全部完成；「可送出」還有未確認的，可切到「可送出」逐筆確認或按「確認全部」'
            else:
                message = '已到最後一筆'
            self.statusBar().showMessage(message, 8000)
            self.log(message)
            if message != '已到最後一筆':          # 全部核對完成：工作區清空，不停在最後一筆
                self.index = -1
                self.card.show_done(message)
                self.table.clearSelection()
