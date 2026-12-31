"""出圖排版的圖頁：燈號與問題檢查、頁次切換、維修一覽表與標準圖頁。"""
from __future__ import annotations

import logging

from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QListWidgetItem, QMenu

from ..core import title_frame
from ..core.sheet_layout import confirm_page, page_code, page_issues, remove_sheet_page, unconfirm_page
from .zoom_area import ZoomArea

# 圖頁燈號：狀態 → (顏色, 說明)
PAGE_BAD, PAGE_CHANGED, PAGE_OK, PAGE_WAIT, PAGE_EMPTY = 'bad', 'changed', 'ok', 'wait', 'empty'
_LIGHTS = {PAGE_BAD: ('#dc2626', '有重疊或超出圖框'), PAGE_CHANGED: ('#f59e0b', '內容與上次匯出的 DXF 不同，需重新匯出'),
           PAGE_OK: ('#16a34a', '沒有重疊或超出圖框'), PAGE_WAIT: ('#94a3b8', '檢查中…'), PAGE_EMPTY: ('#cbd5e1', '尚未插入圖面')}
log = logging.getLogger(__name__)


class LayoutPagesMixin:
    """圖頁清單與檢查。"""

    def _after_page_content_changed(self):
        self._syncing = True
        try:
            self._rebuild_page_combos()
            self._rebuild_block_combo()
            self._rebuild_drawing_list()
        finally:
            self._syncing = False
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    # ------------------------------------------------------------ 圖頁檢查與燈號
    def _page_issues(self, i: int) -> list[dict]:
        """該頁問題 [{text, rects, blocks}]；有實測結果時用實測，否則用圖塊預估外框。"""
        if self._checks is not None:
            return self._checks[i].issues() if i < len(self._checks) else []
        tag = page_code(i)
        return [{'text': t.removeprefix(tag), 'rects': [], 'blocks': ()} for t in page_issues(self._plan, i)]

    def _is_waiting(self, i: int) -> bool:
        return self._stale and (self._checks is None or i == self._page or len(self._checks) != self._plan.page_count)

    def page_state(self, i: int) -> str:
        if not self._plan.blocks_on_page(i):
            return PAGE_EMPTY
        if self._is_waiting(i):
            return PAGE_WAIT
        if self._page_issues(i):
            return PAGE_BAD
        if self._checks is not None and i < len(self._checks) and self._exported and self._checks[i].digest not in self._exported[i:i + 1]:
            return PAGE_CHANGED
        return PAGE_OK

    def _page_row_text(self, i: int) -> str:
        n, state = len(self._plan.blocks_on_page(i)), self.page_state(i)
        tail = {PAGE_BAD: f'　⚠ {len(self._page_issues(i))} 項', PAGE_CHANGED: '　需重新匯出', PAGE_WAIT: '　檢查中…'}.get(state, '')
        return f'{page_code(i)}　{n} 張圖面{tail}'

    def _page_row_tip(self, i: int) -> str:
        state = self.page_state(i)
        if state == PAGE_BAD:
            est = '' if self._checks is not None else '（依預估外框，開啟「CAD 實圖預覽」可依實際圖面檢查）'
            return f'{_LIGHTS[state][1]}{est}\n' + '\n'.join(f'・{x["text"]}' for x in self._page_issues(i))
        return _LIGHTS[state][1]

    def refresh_page_lights(self):
        """重讀上次匯出的內容紀錄並更新圖頁燈號（匯出後呼叫）。"""
        from ..core import dxf_status
        self._exported = dxf_status.exported_pages(self._folder())
        self.refresh_list_pages()

    def _update_page_rows(self):
        self.page_list.blockSignals(True)
        for i in range(self.page_list.count()):
            it = self.page_list.item(i)
            if i >= max(1, self._plan.page_count):
                self._set_list_row(it, i)
                continue
            it.setText(self._page_row_text(i))
            it.setIcon(self._light_icons[self.page_state(i)])
            it.setToolTip(self._page_row_tip(i))
        self.page_list.blockSignals(False)

    def focus_issue(self, page: int, issue: dict):
        """前往問題所在的圖頁，選取相關圖塊並框出位置。"""
        if page != self._page or self._list_at >= 0 or self.std_code():
            self._select_page(page)
        bid = next((b for b in issue.get('blocks') or () if any(x.id == b for x in self._plan.blocks)), '')
        if bid:
            self._selected_id = bid
            self.canvas.set_selected_id(bid)
            self._sync_block_inspector()
        rects = list(issue.get('rects') or [])
        self.canvas.set_focus_rects(rects)
        if rects and self.canvas_zoom.zoom() > 1.0:
            x0, y0, x1, y1 = rects[0]
            c = self.canvas._model_to_screen((x0 + x1) / 2.0, (y0 + y1) / 2.0, *self.canvas._compute_transform(QRectF(self.canvas.rect())))
            vp = self.canvas_zoom.viewport()
            self.canvas_zoom.ensureVisible(int(self.canvas.x() + c.x()), int(self.canvas.y() + c.y()), vp.width() // 3, vp.height() // 3)

    def _on_issue_link(self, href: str):
        if href == 'more':
            menu = QMenu(self)
            for page, issue in self._issues:
                menu.addAction(f'{page_code(page)}　{issue["text"]}'.replace('&', '&&')).triggered.connect(
                    lambda _c=False, p=page, i=issue: self.focus_issue(p, i))
            menu.exec(self.status_lbl.mapToGlobal(self.status_lbl.rect().bottomLeft()))
        elif href.isdigit() and int(href) < len(self._issues):
            self.focus_issue(*self._issues[int(href)])

    def _rebuild_page_combos(self):
        self.page_list.blockSignals(True)
        self.page_list.clear()
        for i in range(max(1, self._plan.page_count)):
            self.page_list.addItem(QListWidgetItem(page_code(i)))
        for i in range(self._list_pages):               # 維修一覽表接在圖面之後，增減圖頁時頁碼自動順延
            self.page_list.addItem(QListWidgetItem(page_code(max(1, self._plan.page_count) + i)))
        self.page_list.setCurrentRow(max(1, self._plan.page_count) + self._list_at if self._list_at >= 0 else min(self._page, self._plan.page_count - 1))
        if self.std_code():
            self.page_list.setCurrentRow(-1)
        self.page_list.blockSignals(False)
        self._update_page_rows()
        self.remove_page_btn.setEnabled(self._plan.page_count > 1 and self._list_at < 0 and not self.std_code())
        box = self.block_page_box
        box.blockSignals(True)
        box.clear()
        for i in range(max(1, self._plan.page_count)):
            box.addItem(page_code(i), i)
        blk = self._selected_block()
        box.setCurrentIndex(min(blk.page if blk else self._page, box.count() - 1))
        box.blockSignals(False)
        self._refresh_confirm_label()

    def _refresh_confirm_label(self):
        tag = page_code(self._page)
        if self._page in self._plan.confirmed_pages:
            self.confirm_lbl.setStyleSheet('color:#166534; font-size:9pt; border:none; background:transparent;')
            self.confirm_lbl.setText(f'✔ {tag} 配置已確認（移動或增減圖面後需重新確認）')
        else:
            issues = page_issues(self._plan, self._page)
            self.confirm_lbl.setStyleSheet('color:#b45309; font-size:9pt; border:none; background:transparent;')
            self.confirm_lbl.setText(f'{tag} 尚未確認' + (f'：{issues[0]}' if issues else ''))
        n_conf = len([p for p in self._plan.confirmed_pages if p < self._plan.page_count])
        self.export_btn.setToolTip(
            f'依各圖頁配置匯出 .dxf 與 .scr（已確認 {n_conf}／{self._plan.page_count} 頁）')

    # ------------------------------------------------------------ 維修一覽表圖頁（預算書產生，唯讀）
    def _folder(self):
        return getattr((self._cad_source or {}).get('data'), 'folder', None)

    def refresh_list_pages(self):
        """重讀預算書的維修一覽表，更新圖頁清單與正在檢視的一覽表。"""
        from ..core import dxf_status
        from ..core.budget.drawing import table_for_folder, table_page_count
        try:
            table = self.list_source() if self.list_source is not None else table_for_folder(self._folder(), self._bridge_name)
            pages = table_page_count(self._plan, table)
        except Exception:  # noqa: BLE001  預算書資料異常不影響排版
            log.exception('無法讀取維修一覽表')
            table, pages = None, 0
        self._list_table, self._list_pages = table, pages
        self._list_changed = dxf_status.list_changed(self._folder(), table)
        was, self._syncing = self._syncing, True
        try:
            if self._list_at >= pages:
                self._list_at = pages - 1
            self._rebuild_page_combos()
        finally:
            self._syncing = was
        self._sync_list_view()
        self._refresh_status()

    def _set_list_row(self, it: QListWidgetItem, row: int):
        changed = self._list_changed
        n = row - max(1, self._plan.page_count) + 1
        it.setText(f'{page_code(row)}　維修一覽表{f"（{n}/{self._list_pages}）" if self._list_pages > 1 else ""}{"　需重新匯出" if changed else ""}')
        it.setIcon(self._light_icons[PAGE_CHANGED if changed else PAGE_OK])
        it.setToolTip(('一覽表與上次匯出的 DXF 不同，需重新匯出\n' if changed else '') + '依預算書自動產生，接在圖面最後一頁之後；新增圖頁時頁碼自動順延')

    def _sync_list_view(self):
        """在排版畫布、一覽表圖頁與標準圖之間切換；檢視後兩者時停用只對圖面有效的按鈕。"""
        std, on = bool(self.std_code()), self._list_at >= 0
        if on or std:
            self.set_tweaking(False)
        if on:
            from ..core.cad.primitives import default_sheet_no
            self.list_view.show_page(self._list_table, self._list_at, max(1, self._plan.page_count), default_sheet_no(self._folder()),
                                     title_frame.active(self._sheet_dir()))
        self.canvas_zoom.setVisible(not on and not std)
        self.list_zoom.setVisible(on and not std)
        self.std_zoom.setVisible(std)
        on = on or std
        self.quick_scale_bar.setVisible(not on)
        self.inspector.setVisible(not on)
        for w in (self.drawing_list, self.place_missing_btn):
            w.setEnabled(not on)
        self.remove_page_btn.setEnabled(self._plan.page_count > 1 and not on)
        self.zoom_lbl.setText(f'{int(round(self._zoom_area().zoom() * 100))}%')

    def _zoom_area(self) -> ZoomArea:
        return self.std_zoom if self.std_code() else self.list_zoom if self._list_at >= 0 else self.canvas_zoom

    def _leave_list_page(self):
        """回到圖面圖頁（離開一覽表或標準圖）。"""
        std = bool(self.std_code())
        if std:
            self.std_panel.leave()
            self.std_view.set_page(None, 0, None)
        if self._list_at >= 0 or std:
            self._list_at = -1
            self._sync_list_view()

    # ------------------------------------------------------------ 標準圖（ST、T、M；整份工作表共用）
    def attach_std(self, cover):
        """加入標準圖清單，勾選與圖檔和封面分頁共用。"""
        from .std_sheet_panel import StdSheetPanel
        self.std_panel = StdSheetPanel(cover)
        self.std_panel.view_requested.connect(self.show_std)
        self.std_panel.refreshed.connect(self._draw_std)
        self._steps_layout.insertWidget(self._std_at, self.std_panel, 2)

    def std_code(self) -> str:
        """正在預覽的標準圖（原圖號）；空白＝沒有。"""
        return self.std_panel.current if self.std_panel is not None else ''

    def show_std(self, code: str):
        self.std_panel.current = code
        self._list_at = -1
        self.page_list.blockSignals(True)
        self.page_list.setCurrentRow(-1)
        self.page_list.blockSignals(False)
        self._draw_std()
        self._sync_list_view()
        self._refresh_status()

    def _draw_std(self):
        if code := self.std_code():
            if self.std_panel.cover.data is None:
                self._select_page(self._page)
                return
            sheets, scene, self.std_view.message = self.std_panel.cover.std_view(code)
            self.std_view.set_page(sheets, 0, scene)
            self._refresh_status()

    def _on_page_clicked(self, it):
        if self.std_code():                     # 清單的選取可能沒有改變，仍要回到圖頁
            self._on_page_row_changed(self.page_list.row(it))

    def _select_page(self, page: int):
        self._leave_list_page()
        self._page = max(0, min(int(page), self._plan.page_count - 1))
        self._syncing = True
        try:
            self.page_list.setCurrentRow(self._page)
            self._rebuild_drawing_list()
        finally:
            self._syncing = False
        vis = self._plan.blocks_on_page(self._page)
        if vis and not any(b.id == self._selected_id for b in vis):
            self._selected_id = vis[0].id
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._cad_overflows = []
        self.canvas.set_cad_preview(None, [], enabled=False)
        self._sync_block_inspector()
        self._refresh_confirm_label()
        self._refresh_status()
        self._schedule_cad_preview(delay_ms=30, changed=False)

    def _on_page_row_changed(self, row: int):
        if self._syncing or row < 0:
            return
        if row >= max(1, self._plan.page_count):
            self._leave_list_page()
            self._list_at = row - max(1, self._plan.page_count)
            self._sync_list_view()
            self._refresh_status()
            return
        self._select_page(row)

    def remove_page(self):
        if remove_sheet_page(self._plan, self._page):
            self._page = max(0, min(self._page, self._plan.page_count - 1))
            self._after_page_content_changed()

    def confirm_current_page(self) -> list[str]:
        issues = confirm_page(self._plan, self._page)
        self._after_page_content_changed()
        if issues:
            self.confirm_lbl.setStyleSheet('color:#b91c1c; font-size:9pt; font-weight:bold; border:none; background:transparent;')
            more = f'（另有 {len(issues) - 1} 項）' if len(issues) > 1 else ''
            self.confirm_lbl.setText(f'⚠ 無法確認：{issues[0]}{more}')
        return issues

    def _mark_page_changed(self, page: int | None = None):
        """③ 區塊移動／旋轉／隱藏後，該頁需重新確認。"""
        p = self._page if page is None else page
        if p in self._plan.confirmed_pages:
            unconfirm_page(self._plan, p)
            self._syncing = True
            try:
                self._rebuild_page_combos()
            finally:
                self._syncing = False
        else:
            self._refresh_confirm_label()
