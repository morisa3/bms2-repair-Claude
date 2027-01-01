"""前後期並排比對檢核（離線版）：沿用橋梁填報助手 SideCompareWidget 原版型。

特色：
- 完整保留原填報助手 21 欄左右並排比對檢核介面（構件分組、位置排序、差異色標、跳至構件、搜尋與勾選篩選、HTML 匯出）。
- 內建「⬇ 下載系統照片」按鈕：針對目前要繪製的橋梁下載前一期／最新期劣化照片到 03.brigdePic。
- 點擊任一劣化列尾 [照片] 直接開啟離線浮動視窗（OfflinePhotoPopupDialog），保留完整文字敘述與本機照片觀看功能，
  不需要連網或開啟網站即可離線使用。
"""
from __future__ import annotations

from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlparse

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

from bridgefill.core.local_files import LOG_DIR
from bridgefill.ui import theme

from ..core import compare
from .offline_photo_popup import OfflinePhotoPopupDialog
from .action_bar import ActionBar
from .wheel_guard import WheelSafeCombo

_PHOTO_TAG_RE = re.compile(r'\s*\[(?:照片(?:\([^)]*\))?|詳情)\]\s*')


def _clean_copied_text(text: str) -> str:
    """清理從比對表格複製的文字（移除列尾 [照片(n)]／[詳情] 連結字樣並正規化空白）。"""
    cleaned = _PHOTO_TAG_RE.sub(' ', str(text or '').replace('\u2029', '\n'))
    lines = [re.sub(r'[ \t]+', ' ', ln).strip() for ln in cleaned.splitlines()]
    return '\n'.join(ln for ln in lines if ln).strip()


class CompareView(QWidget):
    download_requested = Signal()
    photo_copied = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = None
        self.model: compare.SideCompareModel | None = None
        self.title = ''
        self._popup: OfflinePhotoPopupDialog | None = None
        self._render_timer = QTimer(self, singleShot=True, interval=60)     # 切換橋梁：主畫面先更新，連續切換只排版最後一座
        self._render_timer.timeout.connect(self._render_if_shown)
        self._stale = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 6)
        root.setSpacing(6)

        self.info_label = QLabel('')
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.copy_sel_btn = QPushButton('📋 複製選取')
        self.copy_sel_btn.setToolTip('複製目前在比對表格中拖曳選取的文字說明（亦可直接按 Ctrl+C，或於儲存格按右鍵複製該格／該筆說明）')
        self.copy_sel_btn.setEnabled(False)
        self.copy_sel_btn.clicked.connect(self.copy_selected_text)

        self.download_button = QPushButton('⬇ 下載系統照片')
        self.download_button.setToolTip('針對目前這座橋下載最新期與前一期劣化照片至本機 03.brigdePic（已下載會略過；需登入網站）')
        self.download_button.clicked.connect(self.download_requested)

        self.folder_button = QPushButton('📂 照片資料夾')
        self.folder_button.setToolTip('開啟本橋 03.brigdePic 照片資料夾')
        self.folder_button.clicked.connect(self.open_folder)

        self.export_btn = QPushButton('📄 匯出報表 (.html)…')
        self.export_btn.setToolTip('存成獨立 HTML 檔，可用瀏覽器開啟或列印成 PDF')
        self.export_btn.clicked.connect(self.export_html)


        self.action_bar = ActionBar(root)
        self.action_bar.add(self.copy_sel_btn, keep=3)
        self.action_bar.add(self.download_button, keep=9)
        self.action_bar.add(self.folder_button, keep=5)
        self.action_bar.add(self.export_btn, keep=7)

        # ── 篩選、跳轉與選項列（原 SideCompareWidget 版型）──
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)

        filter_row.addWidget(QLabel('跳至構件'))
        self.comp_combo = WheelSafeCombo()
        self.comp_combo.setMinimumWidth(180)
        self.comp_combo.activated.connect(self._jump_to_component)
        filter_row.addWidget(self.comp_combo)

        self.u_box = WheelSafeCombo()
        self.u_box.addItems(['全部 U 值', 'U≧2', 'U≧3'])
        self.u_box.setCurrentIndex(0)
        self.u_box.setToolTip('依劣化嚴重度 U 值篩選（預設顯示全部，與原填報助手比對模式一致）')
        self.u_box.currentIndexChanged.connect(self.render)
        filter_row.addWidget(self.u_box)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText('搜尋位置（A1/P1/S1）、劣化類型、工法或備註…')
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(200)
        self.search_edit.textChanged.connect(self.render)
        filter_row.addWidget(self.search_edit, 1)

        self.only_diff_cb = QCheckBox('只看有差異構件')
        self.only_diff_cb.toggled.connect(self.render)
        self.show_good_cb = QCheckBox('顯示良好／無法檢測列')
        self.show_good_cb.setChecked(True)
        self.show_good_cb.toggled.connect(self.render)
        self.highlight_cb = QCheckBox('差異高亮標示')
        self.highlight_cb.setChecked(True)
        self.highlight_cb.toggled.connect(self.render)

        for cb in (self.only_diff_cb, self.show_good_cb, self.highlight_cb):
            filter_row.addWidget(cb)
        root.addLayout(filter_row)

        def _chip(bg, fg, sym, text):
            return (f'<span style="background:{bg}; color:{fg}; font-weight:bold;">&nbsp;{sym}&nbsp;</span>'
                    f'&nbsp;{text}')
        chips = '&nbsp;&nbsp;&nbsp;'.join((
            _chip('#fef08a', '#713f12', '變', '新增／變動'),
            _chip('#fecaca', '#991b1b', '▲', 'U 值上升'),
            _chip('#dbeafe', '#1e40af', '▼', 'U 值下降'),
            _chip('#dcfce7', '#166534', '✓', '已維修／已消失'),
            _chip('#ffedd5', '#9a3412', '前', '前期獨有'),
        ))
        self.legend_label = QLabel(f'圖例：&nbsp;{chips}&nbsp;&nbsp;&nbsp;<span style="color:#6b7280;">（儲存格右鍵可複製；點 [照片] 開啟詳情）</span>')
        self.legend_label.setTextFormat(Qt.TextFormat.RichText)
        self.legend_label.setToolTip(
            '可直接拖曳選取文字按 Ctrl+C，或於儲存格按右鍵複製該格／該筆說明；點擊 [照片] 開啟離線詳情小窗'
        )
        self.legend_label.setWordWrap(True)
        self.legend_label.setStyleSheet('color:#475569; font-size:9pt;')
        info_row = QHBoxLayout()                # 橋梁統計在左、圖例在右
        info_row.setSpacing(12)
        info_row.addWidget(self.info_label, 3)
        info_row.addWidget(self.legend_label, 2)
        root.addLayout(info_row)

        # ── 主並排檢核檢視區（QTextBrowser，完全離線、支援自由選取與右鍵複製）──
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.browser.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.browser.customContextMenuRequested.connect(self._show_browser_context_menu)
        self.browser.copyAvailable.connect(self.copy_sel_btn.setEnabled)
        self.browser.anchorClicked.connect(self._on_anchor_clicked)
        root.addWidget(self.browser, 1)

        # 向下相容舊屬性名稱
        self.status = self.info_label
        self.query = self.search_edit

        self._sync_header_and_combo()
        self.render()

    def set_data(self, data, title: str = '', *, later: bool = False):
        """later＝比對表稍後再排版（表格長時要 0.1 秒以上）；沒有顯示時等到切換過來才排版。"""
        self.data, self.title = data, title
        if data is None or (data.latest is None and data.prior is None):
            self.model = None
        else:
            self.model = compare.build_side_compare(
                data.prior, data.latest, data.photo_index().get('by_der', {}),
                bridge_title=title,
            )
        self._sync_header_and_combo()
        if later:
            self._stale = True
            self._render_timer.start()
        else:
            self.render()
        # 若離線照片小窗正開著（例：剛下載完本橋照片），同步刷新小窗內容
        if self._popup is not None and self._popup.isVisible() and self.model is not None and self._popup.last_key:
            sec_idx, row_idx = self._popup.last_key
            sec, ar = self.model.get_aligned_row(sec_idx, row_idx)
            if sec is not None and ar is not None:
                self._popup.show_item(
                    self._popup._mode,
                    section_name=sec.display_name,
                    prior_row=ar.left,
                    current_row=ar.right,
                    prior_date=self.model.prior_date,
                    current_date=self.model.current_date,
                    key=(sec_idx, row_idx),
                    copy_target=self.data.other_photos if self.data is not None else None,
                )

    def _sync_header_and_combo(self):
        m = self.model
        self.comp_combo.blockSignals(True)
        self.comp_combo.clear()
        if m is None:
            self.info_label.setText(
                '<b>前後期並排比對檢核（離線版）</b>　｜　這座橋尚未建檔（沒有劣化資料），請先登入網站後執行「① 建立總表資料」。'
            )
            self.export_btn.setEnabled(False)
            self.download_button.setEnabled(self.data is not None)
            self.folder_button.setEnabled(self.data is not None)
            self.comp_combo.addItem('（尚未載入橋梁）', '')
            self.comp_combo.blockSignals(False)
            return

        self.export_btn.setEnabled(True)
        self.download_button.setEnabled(True)
        self.folder_button.setEnabled(True)
        st = m.stats or {}
        inv_txt = f'（ID {m.inventory_id}）' if m.inventory_id else ''
        local_n = st.get('local_photos', 0)
        missing_n = st.get('missing_photos', 0)
        photo_note = f'本機照片 {local_n} 張' + (f'（<span style="color:#b45309;">尚有 {missing_n} 張未下載</span>）' if missing_n else '（已齊全）')
        self.info_label.setText(
            f'<b>{m.bridge}</b>{inv_txt}　｜　{photo_note}　｜　'
            f'構件 {st.get("sections", 0)} 項（異動 {st.get("diff_sections", 0)} 項）　｜　'
            f'前一期缺失 {st.get("prior_defects", 0)} 筆 → 最新期缺失 {st.get("current_defects", 0)} 筆　｜　'
            f'新增 {st.get("added", 0)}、變動 {st.get("changed", 0)}、已維修 {st.get("repaired", 0)}、前期獨有 {st.get("removed", 0)}'
        )
        if missing_n:
            self.download_button.setText(f'⬇ 下載系統照片（缺 {missing_n} 張）')
            theme.primary(self.download_button)
        else:
            self.download_button.setText('⬇ 下載系統照片')
            self.download_button.setProperty('role', '')
            self.download_button.style().unpolish(self.download_button)
            self.download_button.style().polish(self.download_button)

        self.comp_combo.addItem('（全部構件 — 回到頂部）', '')
        for idx, sec in enumerate(m.sections):
            badge, kind = sec.badge_text()
            mark = '' if kind == 'same' else f' [{badge}]'
            self.comp_combo.addItem(f'{idx + 1}. {sec.display_name}{mark}', f'comp-{idx}')
        self.comp_combo.blockSignals(False)

    def _jump_to_component(self, index: int):
        anchor = self.comp_combo.itemData(index)
        self._render_if_shown()
        if not anchor:
            self.browser.verticalScrollBar().setValue(0)
            return
        self.browser.scrollToAnchor(str(anchor))

    def _render_if_shown(self):
        if self._stale and self.isVisible():
            self.render()

    def showEvent(self, event):
        super().showEvent(event)
        self._render_if_shown()

    def render(self, *_):
        self._stale = False
        self._render_timer.stop()
        if self.model is None:
            t = theme.tokens()
            self.browser.setHtml(
                f'<html><body style="background:{t["bg"]}; color:{t["text_muted"]}; font-family:Microsoft JhengHei; '
                f'text-align:center; padding-top:80px; font-size:10.5pt;">'
                f'這座橋尚未建檔（沒有最近兩期劣化資料）。<br><br>'
                f'請先登入左側網站後按上方「<b>① 建立總表資料</b>」建立劣化資料，再按「<b>⬇ 下載系統照片</b>」即可全程離線檢視。'
                f'</body></html>'
            )
            return
        vscroll = self.browser.verticalScrollBar().value()
        min_u = (0, 2, 3)[self.u_box.currentIndex()]
        html_doc = compare.render_side_compare_html(
            self.model,
            only_diff=self.only_diff_cb.isChecked(),
            show_good_unable=self.show_good_cb.isChecked(),
            highlight_diff=self.highlight_cb.isChecked(),
            search=self.search_edit.text(),
            min_u=min_u,
            dark=theme.is_dark(),
            with_photo_links=True,
        )
        self.browser.setHtml(html_doc)
        self.browser.verticalScrollBar().setValue(min(vscroll, self.browser.verticalScrollBar().maximum()))

    def _copy_to_clipboard(self, text: str, feedback_btn: QPushButton | None = None) -> str:
        cleaned = _clean_copied_text(text)
        if not cleaned:
            return ''
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(cleaned)
        if feedback_btn is not None:
            orig = feedback_btn.text()
            feedback_btn.setText('✓ 已複製')
            QTimer.singleShot(1400, feedback_btn, lambda b=feedback_btn, t=orig: b.setText(t))
        return cleaned

    def copy_selected_text(self) -> str:
        """複製目前在比對視窗中選取的文字至剪貼簿。"""
        cur = self.browser.textCursor()
        if not cur.hasSelection():
            return ''
        return self._copy_to_clipboard(cur.selectedText(), self.copy_sel_btn)

    def _cell_text_of(self, table, row: int, col: int) -> str:
        if table is None or row < 0 or row >= table.rows() or col < 0 or col >= table.columns():
            return ''
        cell = table.cellAt(row, col)
        fc, lc = cell.firstCursorPosition(), cell.lastCursorPosition()
        sel = self.browser.textCursor()
        sel.setPosition(fc.position())
        sel.setPosition(lc.position(), sel.MoveMode.KeepAnchor)
        return _clean_copied_text(sel.selectedText())

    def _format_row_text_from_table(self, table, row: int, col: int) -> str:
        """將右鍵所在 21 欄並排表的那一側資料列整理成乾淨可貼上的文字說明。"""
        if table is None or table.columns() < 20 or row < 2:
            return ''
        base = 0 if col < 10 else 11
        side_lbl = '前一期' if base == 0 else '最新期'
        comp = self._cell_text_of(table, 0, base + 1)
        pos = self._cell_text_of(table, row, base)
        d = self._cell_text_of(table, row, base + 1)
        e = self._cell_text_of(table, row, base + 2)
        r = self._cell_text_of(table, row, base + 3)
        u = self._cell_text_of(table, row, base + 4)
        det = self._cell_text_of(table, row, base + 5)
        meth = self._cell_text_of(table, row, base + 6)
        amt = self._cell_text_of(table, row, base + 7)
        unit = self._cell_text_of(table, row, base + 8)
        rem = self._cell_text_of(table, row, base + 9)
        if not any((pos, det, meth, rem)):
            return ''
        lines = [f'【{side_lbl}】{comp} {pos}'.strip()]
        if any((d, e, r, u)):
            lines.append(f'DERU：D={d or "-"} E={e or "-"} R={r or "-"} U={u or "-"}')
        if det:
            lines.append(f'劣化類型：{det}')
        if meth:
            lines.append(f'維修工法：{meth}')
        qty = f'{amt} {unit}'.strip()
        if qty:
            lines.append(f'數量：{qty}')
        if rem:
            lines.append(f'備註：{rem}')
        return '\n'.join(lines)

    def _show_browser_context_menu(self, pos):
        menu = QMenu(self)
        has_sel = self.browser.textCursor().hasSelection()
        act_copy = menu.addAction('📋 複製選取文字\tCtrl+C', self.copy_selected_text)
        act_copy.setEnabled(has_sel)

        cur_at = self.browser.cursorForPosition(pos)
        table = cur_at.currentTable()
        if table is not None:
            cell = table.cellAt(cur_at)
            cell_txt = self._cell_text_of(table, cell.row(), cell.column())
            if cell_txt:
                preview = cell_txt if len(cell_txt) <= 18 else cell_txt[:18] + '…'
                menu.addAction(
                    f'📄 複製此格文字（{preview}）',
                    lambda _c=False, t=cell_txt: self._copy_to_clipboard(t),
                )
            row_txt = self._format_row_text_from_table(table, cell.row(), cell.column())
            if row_txt:
                menu.addAction(
                    '📝 複製此筆完整文字說明',
                    lambda _c=False, t=row_txt: self._copy_to_clipboard(t),
                )

        menu.addSeparator()
        menu.addAction('全選\tCtrl+A', self.browser.selectAll)
        menu.exec(self.browser.viewport().mapToGlobal(pos))

    def _ensure_popup(self) -> OfflinePhotoPopupDialog:
        if self._popup is None:
            self._popup = OfflinePhotoPopupDialog(self)
            self._popup.download_requested.connect(self.download_requested)
            self._popup.photo_copied.connect(self.photo_copied)
        return self._popup

    def _on_anchor_clicked(self, url: QUrl):
        raw = url.toString()
        if not raw.startswith('photo://') or self.model is None or self._stale:     # 畫面仍是前一座橋
            return
        parsed = urlparse(raw)
        side = parsed.netloc or 'current'
        qs = parse_qs(parsed.query)
        try:
            sec_idx = int((qs.get('s') or ['-1'])[0])
            row_idx = int((qs.get('r') or ['-1'])[0])
        except ValueError:
            return
        title = unquote((qs.get('t') or [''])[0])
        sec, ar = self.model.get_aligned_row(sec_idx, row_idx)
        if sec is None or ar is None:
            return
        # 預設：若兩側都有資料則依點擊側開啟（小窗可隨時一鍵切「前後期並排」）
        mode = 'prior' if side == 'prior' else 'current'
        popup = self._ensure_popup()
        popup.show_item(
            mode,
            section_name=sec.display_name,
            prior_row=ar.left,
            current_row=ar.right,
            prior_date=self.model.prior_date,
            current_date=self.model.current_date,
            title=title or f'{sec.display_name} {ar.position}',
            key=(sec_idx, row_idx),
            copy_target=self.data.other_photos if self.data is not None else None,
        )

    def export_html(self):
        m = self.model
        if m is None:
            return
        default_dir = (self.data.folder if self.data is not None else LOG_DIR)
        safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in f'{m.current_date}-{m.bridge}-前後期並排比對.html')
        target, _ = QFileDialog.getSaveFileName(
            self, '匯出前後期並排比對報表', str(Path(default_dir) / safe), 'HTML 網頁報表 (*.html)',
        )
        if not target:
            return
        min_u = (0, 2, 3)[self.u_box.currentIndex()]
        html_doc = compare.render_side_compare_html(
            m,
            only_diff=self.only_diff_cb.isChecked(),
            show_good_unable=self.show_good_cb.isChecked(),
            highlight_diff=self.highlight_cb.isChecked(),
            search=self.search_edit.text(),
            min_u=min_u,
            dark=False,
            with_photo_links=False,
        )
        try:
            Path(target).write_text(html_doc, encoding='utf-8')
        except OSError as err:
            QMessageBox.warning(self, '匯出失敗', str(err))
            return
        if QMessageBox.question(
            self, '匯出完成',
            f'已匯出前後期並排比對報表：\n{target}\n\n要立即以瀏覽器開啟檢視嗎？',
        ) == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_folder(self):
        if self.data is not None:
            target = self.data.photo_root if self.data.photo_root.is_dir() else self.data.folder
            target.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def release(self):
        if self._popup is not None:
            self._popup.close()
            self._popup.deleteLater()
            self._popup = None
