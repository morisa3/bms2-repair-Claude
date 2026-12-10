"""帳密、歷史紀錄、規則表、雙螢幕與操作速查等輔助視窗 Mixin。"""
import json
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.local_files import APP_DIR
from ..core.review import (
    Review, clear_sessions, group_sessions_by_book, group_sessions_by_date, saved_sessions, sessions_before_date,
    sessions_for_dates,
)
from . import credentials, theme
from .review_card import SiteWindow
from .ui_constants import VERSION, history_text


class DialogsMixin:
    def set_workspace_mode(self, mode_index: int):
        """頂部三段滑軌切換（0＝填報作業，1＝前後期並排檢核，2＝工作進度溫度計），共用同一個主視窗不另開新視窗。"""
        idx = max(0, min(2, int(mode_index)))
        if hasattr(self, 'mode_switch') and self.mode_switch.current_index() != idx:
            self.mode_switch.set_index(idx, animate=True, emit=False)
        if not hasattr(self, 'mode_stack'):
            return
        if idx == 1 and hasattr(self, 'side_compare_view'):
            if getattr(self, 'prior_scan', None) and getattr(self, 'current_scan', None):
                self.side_compare_view.sync_from_main(quiet=True)
            else:
                self.side_compare_view.render_view()
            if hasattr(self, 'summary'):
                self.summary.hide()
            self.mode_stack.setCurrentWidget(self.side_compare_view)
        elif idx == 2 and hasattr(self, 'progress_dashboard'):
            if hasattr(self, 'summary'):
                self.summary.hide()
            self.mode_stack.setCurrentWidget(self.progress_dashboard)
            if hasattr(self, 'refresh_list_status'):
                self.refresh_list_status()
        else:
            if hasattr(self, 'summary'):
                self.summary.show()
            self.mode_stack.setCurrentWidget(self.splitter)

    def open_side_compare(self):
        """其他功能 → 前後期並排比對檢核：直接滑動主視窗滑軌切入同視窗內嵌並排比對檢核模式。"""
        self.set_workspace_mode(1)
        if not (getattr(self, 'prior_scan', None) and getattr(self, 'current_scan', None)):
            if self.side_compare_view.model is None and saved_sessions(self.scan_dir, self.review_dir):
                self.side_compare_view.pick_other_bridge()

    def show_quick_guide(self):
        """？操作速查（v4.11 視覺卡片版）：六步驟流程卡片、顏色與按鈕圖例、快捷鍵與進階工具一覽。"""
        dlg = QDialog(self)
        dlg.setWindowTitle(f'快速操作導覽（{VERSION}）')
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # ── 頂部標題導覽條 ──
        hero = QFrame()
        hero.setStyleSheet(
            'QFrame { background: #eef5ff; border: 1px solid #bfdbfe; border-radius: 8px; }'
        )
        h_lay = QVBoxLayout(hero)
        h_lay.setContentsMargins(14, 10, 14, 10)
        h_lay.setSpacing(3)
        h_title = QLabel(f'<span style="font-size:11.5pt; font-weight:bold; color:#0f3a66;">公路橋梁填報助手 {VERSION} — 快速操作導覽</span>')
        h_sub = QLabel(
            '先在左側登入網站 → 頂部輸入<b>橋名或純數字 ID</b> 按「<b>▶ 開始掃描</b>」（或按「<b>總表／排程掃描</b>」批次處理）→ 依下方 ①～⑥ 完成填報；'
            '掃描全程唯讀，確認送出後每筆皆自動回讀核對。'
        )
        h_sub.setWordWrap(True)
        h_sub.setStyleSheet('color:#334155; font-size:9pt; border:none;')
        h_title.setStyleSheet('border:none;')
        h_lay.addWidget(h_title)
        h_lay.addWidget(h_sub)
        outer.addWidget(hero)

        tabs = QTabWidget()

        # ════════════════════════ 分頁 1：六步驟作業流程圖 ════════════════════════
        tab_flow = QWidget()
        tf_lay = QVBoxLayout(tab_flow)
        tf_lay.setContentsMargins(10, 10, 10, 10)
        tf_lay.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        step_cards = (
            ('① 核對缺失', '#0067c0', '#f0f7ff',
             '優先檢查黃底「需人工判讀」與綠底「程式建議(待確認)」；可用「改配對」「★ 套用樣態／Excel 規則」調整後按「確認並下一筆」。'
             '點選「良好／無法檢測照片」可直達最終照片編輯頁。'),
            ('② 回填網站', '#1b5e20', '#f1f8f2',
             '以「灰字原值 ➜ 粗藍新值」逐欄檢視所有將送出的變更；篩選「✓ 可立即送出」確認無誤後，按綠色「整批送出」自動寫入網站並回讀核對。'),
            ('③ 填寫意見', '#9a4d00', '#fffaf0',
             '可切換「詳細版／精簡版」，右上方橘色卡片集中填完【…】待填與待選項目（填完自動收合），預覽無誤後一鍵寫入網站檢測員意見。'),
            ('④ 基本照片', '#0369a1', '#f0f9ff',
             '不需先掃描：左上直接「選擇橋梁…」（支援純數字 ID）或「從總表選橋…」，拖曳六張照片入格上傳；內建「修正照片標題」與「各縣市標題設定」。'),
            ('⑤ 下橋路徑／匯出', '#4338ca', '#f5f3ff',
             '上方「下橋路徑與輔助設備」內嵌 ABCD 說明，可獨立選橋並單獨寫入本機／Google 總表；下方一鍵匯出 6 張工作表前後期比對 Excel。'),
            ('🌡 工作進度溫度計（滑軌第 3 頁）', '#0f766e', '#f0fdfa',
             '主視窗頂部滑軌第 3 頁：管理本機 Excel／Google 試算表目標、增量掃描 BMS2 網站檢測日期並寫入總表末欄，即時呈現雙軌 10 格升溫溫度計、週橋孔產能與預估完工日。'),
        )
        for idx, (title, accent, bg, desc) in enumerate(step_cards):
            card = QFrame()
            card.setStyleSheet(
                f'QFrame {{ background: {bg}; border: 1px solid #d5dce6; border-left: 4px solid {accent}; border-radius: 6px; }}'
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(4)
            tl = QLabel(f'<b style="color:{accent}; font-size:9.8pt;">{title}</b>')
            tl.setStyleSheet('border:none;')
            dl = QLabel(desc)
            dl.setWordWrap(True)
            dl.setStyleSheet('color:#334155; font-size:8.8pt; border:none;')
            cl.addWidget(tl)
            cl.addWidget(dl, 1)
            grid.addWidget(card, idx // 2, idx % 2)
        tf_lay.addLayout(grid, 1)

        fast_box = QFrame()
        fast_box.setObjectName('WarnBanner')
        fb_lay = QHBoxLayout(fast_box)
        fb_lay.setContentsMargins(12, 8, 12, 8)
        fb_lbl = QLabel(
            '<b>⚡ 別人已填完網站，只想寫意見與下橋路徑？</b><br>'
            '按 ① 的「<b>認可已完成（跳過①②）</b>」→ 程式會先幫您檢核漏填／空白欄位（雙擊可跳回補填）；'
            '認可後 ③ 直接依網站現值產出意見，⑤ 改採「最大化模糊比對」輸出比對 Excel 供自行核對，且<b>不會自動同步覆寫總表</b>。'
        )
        fb_lbl.setWordWrap(True)
        fb_lbl.setStyleSheet('color:#7c3a00; font-size:8.8pt; border:none;')
        fb_lay.addWidget(fb_lbl)
        tf_lay.addWidget(fast_box)
        tabs.addTab(tab_flow, '🧭 六步驟作業流程')

        # ════════════════════════ 分頁 2：顏色與按鈕圖例 ════════════════════════
        tab_color = QWidget()
        tc_lay = QVBoxLayout(tab_color)
        tc_lay.setContentsMargins(12, 10, 12, 10)
        tc_lay.setSpacing(8)

        tc_lay.addWidget(QLabel('<b>一、表格與總表底色意義</b>'))
        color_specs = (
            ('黃底', '#fff2cc', '#8a5a00', '#e6c25a', '待人工處理：需人工判讀、配對未確認、填寫需確認；Google 試算表橋名黃底代表已完成／已填下橋路徑。'),
            ('淺綠底', '#e2efda', '#1b5e20', '#9ccc65', '程式高信心建議（待確認）／可送出；本機 Excel 橋梁總表中橋名綠底代表 ①②③ 全數完成。'),
            ('藍底', '#ddebf7', '#00549e', '#64b5f6', '已送出並回讀一致；在核對卡片中代表「已修改、與網站現值不同」的欄位。'),
            ('橘底', '#f8cbad', '#9a3412', '#f4a261', '異常／特別注意：送出待確認或失敗、精簡版意見 E≧3 需人工判斷、或總表與系統資料不符。'),
        )
        for tag, bg, fg, bd, desc in color_specs:
            row_w = QFrame()
            row_w.setStyleSheet('QFrame { background:#ffffff; border:1px solid #e2e8f0; border-radius:6px; }')
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(10, 6, 10, 6)
            rl.setSpacing(10)
            pill = QLabel(tag)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill.setFixedWidth(72)
            pill.setStyleSheet(
                f'background:{bg}; color:{fg}; border:1px solid {bd}; border-radius:10px; padding:3px 6px; font-weight:bold;'
            )
            dl = QLabel(desc)
            dl.setWordWrap(True)
            dl.setStyleSheet('color:#334155; border:none;')
            rl.addWidget(pill)
            rl.addWidget(dl, 1)
            tc_lay.addWidget(row_w)

        tc_lay.addSpacing(4)
        tc_lay.addWidget(QLabel('<b>二、按鈕三級色系一眼辨識風險</b>'))
        btn_specs = (
            ('藍色主按鈕', '#0067c0', '#ffffff', '查詢、掃描、確認並下一筆、輸出本機 Excel 等不直接改寫網站／雲端的主要作業。'),
            ('綠色寫入鈕', '#1b7a3d', '#ffffff', '實際寫入網站或總表的動作（整批送出、寫入意見、上傳照片、單獨寫入總表、寫入新規則）。'),
            ('紅框警示鈕', '#ffffff', '#b91c1c', '停止目前作業、清除資料等需特別留意的操作。'),
        )
        for tag, bg, fg, desc in btn_specs:
            row_w = QFrame()
            row_w.setStyleSheet('QFrame { background:#ffffff; border:1px solid #e2e8f0; border-radius:6px; }')
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(10, 6, 10, 6)
            rl.setSpacing(10)
            border_c = '#dc2626' if bg == '#ffffff' else bg
            pill = QLabel(tag)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill.setFixedWidth(90)
            pill.setStyleSheet(
                f'background:{bg}; color:{fg}; border:1.5px solid {border_c}; border-radius:6px; padding:3px 6px; font-weight:bold;'
            )
            dl = QLabel(desc)
            dl.setWordWrap(True)
            dl.setStyleSheet('color:#334155; border:none;')
            rl.addWidget(pill)
            rl.addWidget(dl, 1)
            tc_lay.addWidget(row_w)
        tc_lay.addStretch()
        tabs.addTab(tab_color, '🎨 顏色與按鈕速查')

        # ════════════════════════ 分頁 3：快捷鍵與進階工具 ════════════════════════
        tab_keys = QWidget()
        tk_lay = QVBoxLayout(tab_keys)
        tk_lay.setContentsMargins(12, 10, 12, 10)
        tk_lay.setSpacing(10)

        tk_lay.addWidget(QLabel('<b>一、核對與掃描常用快捷鍵</b>'))
        key_grid = QGridLayout()
        key_grid.setHorizontalSpacing(10)
        key_grid.setVerticalSpacing(6)
        shortcuts = (
            ('Enter', '在頂部「橋名」欄輸入橋名或純數字二代系統 ID 後按 Enter，直接開始查詢掃描'),
            ('Alt + ↓', '① 核對缺失：確認目前這一筆並自動跳到下一筆待處理缺失'),
            ('Alt + ↑', '① 核對缺失：回到上一筆缺失'),
            ('Alt + → / F2', '① 核對缺失：開啟／關閉「修改本期」編輯模式（單手方向鍵順手切換，亦保留 Ctrl + E）'),
            ('Ctrl + Enter', '① 核對缺失（編輯中）：直接儲存修改、確認本筆並跳下一筆'),
            ('Alt + ←', '① 核對缺失：依目前勾選期別快速開啟缺失照片'),
        )
        for r, (ktxt, desc) in enumerate(shortcuts):
            cap = QLabel(ktxt)
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cap.setFixedWidth(108)
            cap.setStyleSheet(
                'background:#f1f5f9; color:#0f172a; border:1px solid #94a3b8; border-bottom:2px solid #64748b; '
                'border-radius:5px; padding:3px 8px; font-family:Consolas; font-weight:bold;'
            )
            dl = QLabel(desc)
            dl.setWordWrap(True)
            dl.setStyleSheet('color:#334155;')
            key_grid.addWidget(cap, r, 0)
            key_grid.addWidget(dl, r, 1)
        key_grid.setColumnStretch(1, 1)
        tk_lay.addLayout(key_grid)

        tk_lay.addWidget(QLabel('<b>二、實用進階工具入口</b>'))
        tips_box = QFrame()
        tips_box.setObjectName('BasicBar')
        tb_lay = QVBoxLayout(tips_box)
        tb_lay.setContentsMargins(12, 8, 12, 8)
        tb_lay.setSpacing(6)
        tips = (
            '<b>• 頂部「總表／排程掃描」</b>：模式 A 從總表勾選多座橋立即批次掃描；模式 B 出外檢設定監看時段自動輪詢（四層防半成品保護）。',
            '<b>• 頂部「網站移至副螢幕」</b>：接上雙螢幕時一鍵把左側網站彈出到副螢幕最大化，主視窗專注核對工作區。',
            '<b>• 劣化規則與維修單價管理</b>（其他功能 → ⚙ 設定）：可直接在程式新增規則並自動同步團隊 Google 規則管理表；遇未命中規則劣化時也會智慧推薦既有規則「補充關鍵字」。',
            '<b>• 本機 Excel 比對導入 Google 試算表</b>（其他功能 → 年度總表初始化）：一鍵比對並將本機已完成橋梁導入雲端 Google 試算表。',
        )
        for t in tips:
            lbl = QLabel(t)
            lbl.setWordWrap(True)
            lbl.setStyleSheet('color:#334155; font-size:9pt; border:none;')
            tb_lay.addWidget(lbl)
        tk_lay.addWidget(tips_box)
        tk_lay.addStretch()
        tabs.addTab(tab_keys, '⌨ 快捷鍵與進階工具')

        outer.addWidget(tabs, 1)

        from ..core.local_files import DOCS_DIR, resolve_existing
        footer = QHBoxLayout()
        manual_path = resolve_existing(DOCS_DIR / '操作說明.md', APP_DIR / 'docs' / '操作說明.md')
        if manual_path.is_file():
            open_doc = QPushButton('開啟完整操作說明')
            open_doc.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(manual_path))))
            footer.addWidget(open_doc)
        footer.addStretch()
        close_btn = QPushButton('關閉')
        theme.primary(close_btn)
        close_btn.clicked.connect(dlg.accept)
        footer.addWidget(close_btn)
        outer.addLayout(footer)

        dlg.resize(740, 560)
        dlg.exec()

    def logout_site(self):
        """其他功能 → ⚙ 設定 → 登出 BMS2 網站：開啟網站的登出頁（與網站頁首「登出」相同），不刪除任何本機資料。
        掃描、送出等作業進行中不登出；監看排程會先暫停（網站登出後無法輪詢）。"""
        from ..site.session import LOGOUT_URL
        if self.busy:
            QMessageBox.information(self, '登出 BMS2 網站', '目前有作業進行中（掃描、送出或寫入），請等完成或按停止後再登出。')
            return False
        watch = getattr(self, 'watch_queue', None)
        watching = bool(watch is not None and watch.enabled and watch.pending_items())
        text = '確定登出 BMS2 網站？\n\n登出後左側網站回到登入頁，掃描與回填網站前需重新登入；本機資料（掃描檔、核對進度）不受影響。'
        if watching:
            text += '\n\n⚠ 監看排程會一併暫停（剩餘橋梁保留在佇列，重新登入後可在「總表／排程掃描」重新啟用）。'
        if QMessageBox.question(self, '登出 BMS2 網站', text) != QMessageBox.StandardButton.Yes:
            return False
        if watching:
            watch.enabled = False
            if hasattr(self, 'update_schedule_label'):
                self.update_schedule_label()
        self.show_site(True)
        self.view.open(LOGOUT_URL)
        self.log('已登出 BMS2 網站（左側網站回到登入頁）' + ('；監看排程已暫停' if watching else ''))
        return True

    def login_dialog(self):
        """其他功能 → 記住帳號密碼：可存多組（以標籤區分，例：雲林、嘉義），存在 Windows 認證管理員；
        登入頁開啟時自動填入「預設」那組，其他組從「其他功能 → 登入頁填入帳號」選擇。驗證與登入仍由使用者操作。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('記住帳號密碼')
        listing = QListWidget()
        label, user, secret = QLineEdit(), QLineEdit(), QLineEdit()
        label.setPlaceholderText('例：雲林縣、嘉義縣（空白時用帳號）')
        secret.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox('顯示密碼')
        show.toggled.connect(lambda on: secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        tip = QLabel('可以記住多組帳號密碼，每組加一個標籤。帳號密碼存在 Windows「認證管理員」'
                     '（控制台 → 認證管理員 → Windows 認證 → BridgeFill:bms2:標籤），由 Windows 加密保存，'
                     '程式資料夾與紀錄都不會有密碼。登入頁開啟時自動填入「預設」那組；要用其他組，'
                     '從「其他功能 → 登入頁填入帳號」選擇。「我不是機器人」與「確定登入」仍由你操作。')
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

    def fill_account_menu(self):
        """其他功能 → 登入頁填入帳號：列出記住的帳號（標籤），選了就填入登入頁並設為預設。"""
        self.account_menu.clear()
        found = credentials.accounts()
        if not found:
            self.account_menu.addAction('（尚未記住帳號，請先到「記住帳號密碼…」新增）').setEnabled(False)
        chosen = credentials.default_label()
        for name, account in found:
            action = self.account_menu.addAction(f"{name}（{account}）" + ('　★' if name == chosen else ''),
                                                 lambda n=name: self.use_account(n))
            action.setEnabled('/public/public/login' in self.view.url().toString())

    def use_account(self, label):
        credentials.set_default(label)
        self.autofill_login(force=True)
        self.log(f'登入頁已填入帳號（標籤 {label}），請勾選驗證後按「確定登入」')

    def autofill_login(self, _ok=True, force=False):
        """左側網站開到登入頁時填入預設帳號的帳號密碼（不勾驗證、不按登入）；force：覆蓋已填的值（換帳號）。"""
        if '/public/public/login' not in self.view.url().toString():
            return
        saved = credentials.load()
        if saved:
            self.view.page().runJavaScript(credentials.LOGIN_FILL_JS % (json.dumps(saved[0]), json.dumps(saved[1]),
                                                                        'true' if force else 'false'))

    def fill_history(self):
        """歷史紀錄先依橋梁總表分組（目前同步的總表排最前、舊資料最後），每份總表內再依檢測日期分組（由新到舊）；
        下載其他總表的資料也不會混在一起。每個日期子選單可一鍵清除該日紀錄。"""
        self.history_menu.clear()
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        if not sessions:
            self.history_menu.addAction('（尚無掃描紀錄）').setEnabled(False)
        else:
            current = self.list_book_name() if hasattr(self, 'list_book_name') else ''
            for book, items in group_sessions_by_book(sessions, current):
                mark = '★ ' if book == current else ''
                book_menu = self.history_menu.addMenu(f'📘 {mark}{book}（{len(items)} 座）')
                for date_str, group in group_sessions_by_date(items):
                    sub = book_menu.addMenu(f'📅 {date_str}（{len(group)} 座）')
                    for item in group:
                        sub.addAction(history_text(item), lambda p=item['path']: self.resume(p))
                    sub.addSeparator()
                    sub.addAction(f'🗑 清除 {date_str} 這份總表的紀錄（{len(group)} 筆）…',
                                  lambda g=list(group), d=date_str: self.clear_history_items(g, d))
        self.history_menu.addSeparator()
        clear = self.history_menu.addAction('清除歷史紀錄（依日期篩選／多選）…', self.clear_history)
        clear.setEnabled(bool(sessions))

    def choose_history(self, sessions):
        """勾選要清除的歷史紀錄（支援依檢測日期篩選、勾選單一日期或早於指定日期）；回傳選取的項目。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('清除歷史紀錄（可依檢測日期篩選）')
        grouped = group_sessions_by_date(sessions)
        ordered = [item for _, grp in grouped for item in grp]
        selected_paths = set()

        date_combo = QComboBox()
        date_combo.addItem(f'全部日期（{len(ordered)} 筆）', '__ALL__')
        for date_str, grp in grouped:
            date_combo.addItem(f'{date_str}（{len(grp)} 筆）', date_str)
        pick_date_btn = QPushButton('勾選此日期全部')
        pick_older_btn = QPushButton('勾選早於此日期')
        count_label = QLabel('已勾選 0 筆')
        listing = QListWidget()

        def rebuild():
            listing.blockSignals(True)
            listing.clear()
            chosen_date = date_combo.currentData()
            visible_items = ordered if chosen_date == '__ALL__' else sessions_for_dates(ordered, [chosen_date])
            for item in visible_items:
                row = QListWidgetItem(history_text(item))
                row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                row.setData(Qt.ItemDataRole.UserRole, item)
                row.setCheckState(Qt.CheckState.Checked if Path(item['path']) in selected_paths
                                  else Qt.CheckState.Unchecked)
                listing.addItem(row)
            listing.blockSignals(False)
            pick_date_btn.setEnabled(chosen_date != '__ALL__')
            pick_older_btn.setEnabled(chosen_date not in ('__ALL__', '未知日期'))
            count_label.setText(f'已勾選 {len(selected_paths)} 筆（目前顯示 {listing.count()} 筆）')

        def on_item_changed(row_item):
            item = row_item.data(Qt.ItemDataRole.UserRole)
            path = Path(item['path'])
            if row_item.checkState() == Qt.CheckState.Checked:
                selected_paths.add(path)
            else:
                selected_paths.discard(path)
            count_label.setText(f'已勾選 {len(selected_paths)} 筆（目前顯示 {listing.count()} 筆）')

        def check_visible(on):
            for i in range(listing.count()):
                item = listing.item(i).data(Qt.ItemDataRole.UserRole)
                if on:
                    selected_paths.add(Path(item['path']))
                else:
                    selected_paths.discard(Path(item['path']))
            rebuild()

        def check_this_date():
            chosen_date = date_combo.currentData()
            if chosen_date == '__ALL__':
                return
            for item in sessions_for_dates(ordered, [chosen_date]):
                selected_paths.add(Path(item['path']))
            rebuild()

        def check_older():
            chosen_date = date_combo.currentData()
            older = sessions_before_date(ordered, chosen_date)
            for item in older:
                selected_paths.add(Path(item['path']))
            date_combo.setCurrentIndex(0)
            rebuild()

        listing.itemChanged.connect(on_item_changed)
        date_combo.currentIndexChanged.connect(rebuild)
        pick_date_btn.clicked.connect(check_this_date)
        pick_older_btn.clicked.connect(check_older)

        buttons = QDialogButtonBox()
        everything = buttons.addButton('全選目前顯示', QDialogButtonBox.ButtonRole.ActionRole)
        nothing = buttons.addButton('全不選', QDialogButtonBox.ButtonRole.ActionRole)
        remove = buttons.addButton('清除勾選的紀錄', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        everything.clicked.connect(lambda: check_visible(True))
        nothing.clicked.connect(lambda: (selected_paths.clear(), rebuild()))
        remove.clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel('檢測日期'))
        filter_row.addWidget(date_combo)
        filter_row.addWidget(pick_date_btn)
        filter_row.addWidget(pick_older_btn)
        filter_row.addStretch()
        filter_row.addWidget(count_label)

        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('勾選要清除的紀錄（可先依檢測日期篩選，或一鍵勾選單日／早於指定日期）。\n'
                                '只刪除本機紀錄，不影響網站資料；「判讀結果」資料夾的比對 Excel 不會刪除。'))
        layout.addLayout(filter_row)
        layout.addWidget(listing, 1)
        layout.addWidget(buttons)
        dialog.resize(780, 460)
        rebuild()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        return [item for item in ordered if Path(item['path']) in selected_paths]

    def clear_history_items(self, items, date_str=''):
        """刪除指定的本機歷史紀錄（同一份總表、同一檢測日期）；只刪本機檔案，不影響網站。"""
        if self.busy or not items or not self.confirm_clear(items):
            return
        removed = clear_sessions(items, self.scan_dir, self.review_dir)
        self.log(f'已清除 {date_str} 的 {len(items)} 筆歷史紀錄（{len(removed)} 個檔案）')
        current = (self.review.bridge, self.review.current_date)
        if any((i['bridge'], i['date']) == current for i in items):
            self.reset_session()

    def clear_history_by_date(self, date_str):
        """直接刪除指定檢測日期的全部本機歷史紀錄。"""
        if self.busy:
            return
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        items = sessions_for_dates(sessions, [date_str])
        if not items or not self.confirm_clear(items):
            return
        removed = clear_sessions(items, self.scan_dir, self.review_dir)
        self.log(f'已清除 {date_str} 的 {len(items)} 筆歷史紀錄（{len(removed)} 個檔案）')
        current = (self.review.bridge, self.review.current_date)
        if any((i['bridge'], i['date']) == current for i in items):
            self.reset_session()

    def confirm_clear(self, items):
        names = '\n'.join(f'・{history_text(i)}' for i in items[:10]) + (f'\n…另 {len(items) - 10} 筆' if len(items) > 10 else '')
        return QMessageBox.question(self, '清除歷史紀錄', f'確定清除 {len(items)} 筆紀錄？清除後無法復原：\n{names}') \
            == QMessageBox.StandardButton.Yes

    def clear_history(self):
        if self.busy:
            return
        sessions = saved_sessions(self.scan_dir, self.review_dir)
        items = self.choose_history(sessions)
        if not items or not self.confirm_clear(items):
            return
        removed = clear_sessions(items, self.scan_dir, self.review_dir)
        self.log(f'已清除 {len(items)} 筆歷史紀錄（{len(removed)} 個檔案）')
        current = (self.review.bridge, self.review.current_date)
        if any((i['bridge'], i['date']) == current for i in items):
            self.reset_session()

    def reset_session(self):
        """目前開著的紀錄被清除：清空畫面，避免之後自動存檔又把紀錄寫回來。"""
        self.pairs, self.auto_pairs, self.visible, self.fill_items, self.good_unable_rows = [], [], [], [], []
        self.review, self.review_file, self.index = Review(), None, -1
        self.refresh_table()
        self.refresh_fill_table()
        self.buttons['export'].setEnabled(False)
        self.tabs.setCurrentWidget(self.check_page)
        self.summary.setText('目前的紀錄已清除。輸入橋名按「開始」重新掃描，或從「歷史紀錄」開啟其他紀錄。')

    def choose_bridge(self, name, bridges):
        """查詢到多座相似的橋（例：龍門大橋、龍門大橋(2)）時請使用者選擇；取消回傳 None。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('請確認橋梁')
        listing = QListWidget()
        for bridge in bridges:
            latest = bridge.latest.date if bridge.latest else '—'
            listing.addItem(f'{bridge.name}｜橋梁系統ID {bridge.inventory_id}｜{bridge.agency}｜{bridge.place}｜'
                            f'最新檢測 {latest}')
        exact = [i for i, b in enumerate(bridges) if b.name == name]
        listing.setCurrentRow(exact[0] if exact else 0)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        listing.itemDoubleClicked.connect(lambda _: dialog.accept())
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f'「{name}」查到 {len(bridges)} 座橋，請選擇要處理的橋梁：'))
        layout.addWidget(listing)
        layout.addWidget(buttons)
        dialog.resize(720, 320)
        return bridges[listing.currentRow()] if dialog.exec() == QDialog.DialogCode.Accepted else None

    def refresh_screens(self):
        """有兩個以上螢幕才能使用「網站移至副螢幕」（單一頂部工具列按鈕控制）。"""
        many = len(QGuiApplication.screens()) > 1
        btn = self.buttons.get('screens')
        if btn is None:
            return
        checked = self.site_window is not None or btn.isChecked()
        enabled = many or checked
        tip = (
            '點此將副螢幕上的網站收回主視窗左側' if checked else
            ('將左側網站彈出移至另一個螢幕獨立顯示，主視窗專注工作區（再次點擊收回）' if many else '只偵測到一個螢幕，接上副螢幕即可啟用')
        )
        btn.blockSignals(True)
        btn.setChecked(checked)
        btn.setText('收回網站視窗' if checked else '網站移至副螢幕')
        btn.setEnabled(enabled)
        btn.setToolTip(tip)
        btn.blockSignals(False)

    def other_screen(self):
        """主視窗不在的那個螢幕（沒有時回傳 None）。"""
        here = self.screen() or QGuiApplication.primaryScreen()
        return next((s for s in QGuiApplication.screens() if s is not here), None)

    def split_screens(self, on):
        """網站移到另一個螢幕的獨立視窗（最大化），主視窗只留工作區；關掉網站視窗或再次點擊即收回。"""
        if on and self.site_window is None:
            screen = self.other_screen()
            if screen is None:
                btn = self.buttons.get('screens')
                if btn is not None:
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
                self.refresh_screens()
                QMessageBox.information(self, '網站移至副螢幕', '只偵測到一個螢幕，無法將網站移至另一個螢幕。')
                return
            window = SiteWindow(self.dock_sites)
            window.setWindowTitle(f'公路橋梁填報助手 {VERSION}－網站')
            layout = QVBoxLayout(window)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(self.sites)                    # 從主視窗的分隔區移到網站視窗
            self.sites.show()
            window.setGeometry(screen.availableGeometry())
            window.showMaximized()
            self.site_window = window
            if self.site_mode() == 'none':
                self.set_site_mode(self.chosen_mode)
            self.log(f'副螢幕模式：網站已移至另一個螢幕（{screen.name()}），主視窗專注工作區')
            theme.show_toast(self, '✓ 網站已移至副螢幕獨立顯示', kind='info')
        elif not on and self.site_window is not None:
            self.dock_sites()
        self.remember_setting('split_screens', bool(on))
        self.refresh_screens()

    def dock_sites(self):
        """網站收回主視窗左側。"""
        window, self.site_window = self.site_window, None
        if window is None:
            return
        self.splitter.insertWidget(0, self.sites)
        self.sites.show()
        window.closing = None
        window.close()
        window.deleteLater()
        btn = self.buttons.get('screens')
        if btn is not None and btn.isChecked():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
            self.remember_setting('split_screens', False)
        self.refresh_screens()
        self.set_site_mode(self.chosen_mode)
        self.log('副螢幕模式：網站已收回主視窗')
        theme.show_toast(self, '✓ 網站已收回主視窗', kind='info')
