"""出圖排版左側的圖面清單：分類、勾選插入與補上缺漏圖面。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListWidgetItem

from ..core.flow import plan_flow_key
from ..core.annotations import PLAN_PARTS
from ..core.drawing_marks import drawing_marks, numbers_text
from ..core.local_detail import KEY_COMBO
from ..core.sheet_layout import (
    block_id_for, BLOCK_LOCAL_DETAIL, BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL,
    BLOCK_SECTION_DETAIL, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, DrawingItem, LOCAL_DETAIL_BY_KEY, page_code,
    ROTATABLE_KINDS, unconfirm_page,
)
from ..core.layout_catalog import drawing_catalog, item_placement, place_drawing, place_drawings, remove_drawing, span_group_label
from bridgefill.ui import theme

_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1       # 圖面清單各列所屬分類


class LayoutDrawingsMixin:
    """圖面清單。"""

    def _catalog(self) -> list[DrawingItem]:
        items = drawing_catalog(
            int(self._context.get('span_count', 1) or 1),
            self._context.get('photos') or [],
            self._listed_groups(),
            local_details={k: self._local_titles.get(k, '') for k in (*self._local_titles, *self._plan.placed_details())},
            plan_parts=getattr(self, '_plan_parts', ()),
        )
        # 局部斷面圖已有「主梁及橋面板」合併圖：舊的修復示意圖只在已插入時列出，避免兩張相同內容
        old = KEY_COMBO in self._local_titles and not any(b.kind == BLOCK_SECTION_DETAIL and b.visible for b in self._plan.blocks)
        return [x for x in items if not (old and x.kind == BLOCK_SECTION_DETAIL)]

    def _listed_groups(self) -> list[tuple[str, int, str]]:
        """標註的分組圖面，加上已插入但已無標註對應的側視圖（例舊版「主梁」合併圖），才能在清單取消勾選。"""
        out = list(getattr(self, '_out_groups', []))
        for b in self._plan.blocks if self._plan is not None else ():
            key = (b.kind, b.ref_no, b.group)
            if b.visible and b.group and b.kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT) and key not in out:
                out.append(key)
        return out

    def set_local_details(self, titles: dict[str, str]):
        """可插入的局部斷面圖（與製圖區「局部斷面圖」頁相同）。"""
        if titles != self._local_titles:
            self._local_titles = dict(titles)
            if self._plan is not None:
                self._rebuild_list_quietly()

    def place_local_detail(self, key: str, on: bool):
        """製圖區勾選局部斷面圖：插入目前圖頁；取消勾選則自圖頁移除。"""
        ref, title = LOCAL_DETAIL_BY_KEY[key]
        item = DrawingItem(block_id_for(BLOCK_LOCAL_DETAIL, ref), BLOCK_LOCAL_DETAIL, ref, '局部斷面圖', self._local_titles.get(key) or title)
        if on == (item_placement(self._plan, item) is not None):
            return
        if on:
            self._selected_id = place_drawing(self._plan, item, self._page, context=self._place_context()).id
        else:
            remove_drawing(self._plan, item)
        self._after_page_content_changed()

    def set_plan_parts(self, parts: list[str]):
        """下構平面圖可單獨插入的構件圖面（依基本資料）。"""
        if list(parts) != list(getattr(self, '_plan_parts', ())):
            self._plan_parts = list(parts)
            self._rebuild_drawing_list()

    def set_output_groups(self, groups: list[tuple[str, int, str]]):
        """缺失標註的輸出分組變更 → 圖面清單同步列出可重複出圖的分組圖面。"""
        groups = list(groups or [])
        if groups == getattr(self, '_out_groups', []):
            return
        self._out_groups = groups
        self._rebuild_drawing_list()

    def _rebuild_drawing_list(self):
        lst = self.drawing_list
        scroll = lst.verticalScrollBar().value()
        lst.blockSignals(True)
        lst.clear()
        cur = self._page
        last_group = None
        catalog = self._catalog()
        folded = self._folded_groups(catalog)
        self._marks = marks = self._drawing_marks(catalog)
        for item in catalog:
            if item.group != last_group:
                last_group = item.group
                n = sum(item_placement(self._plan, x) is not None for x in catalog if x.group == last_group)
                rows = [marks[x.key] for x in catalog if x.group == last_group and x.key in marks]
                miss = {a.id for m in rows for a in m.missing}
                total = {a.id for m in rows for a in m.text}
                note = f'　{len(miss)} 處未出圖' if miss else f'　缺失 {len(total)} 處' if total else ''
                head = QListWidgetItem(f'{"▸" if last_group in folded else "▾"} {last_group}{note}{f"　已插入 {n}" if n else ""}')
                head.setData(_GROUP_ROLE, last_group)
                f = head.font()
                f.setBold(True)
                head.setFont(f)
                head.setFlags(Qt.ItemFlag.ItemIsEnabled)
                head.setForeground(QColor(self._missing_color() if miss else '#475569'))
                lst.addItem(head)
            on_page = item_placement(self._plan, item)
            suffix = '' if on_page in (None, cur) else f'（在 {page_code(on_page)}）'
            mark = marks.get(item.key)
            it = QListWidgetItem(f'  {item.title}{self._mark_text(mark, on_page is not None)}{suffix}')
            # 不交給 Qt 處理勾選框點擊，改由整列點一下切換（_on_drawing_item_clicked），避免只能點小方框
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it.setCheckState(Qt.CheckState.Checked if on_page == cur else Qt.CheckState.Unchecked)
            if suffix:
                it.setForeground(QColor('#94a3b8'))
            if mark is not None:
                it.setToolTip(self._mark_tip(mark, on_page is not None))
                if mark.missing:
                    it.setForeground(QColor(self._missing_color()))
            it.setData(Qt.ItemDataRole.UserRole, item.key)
            it.setData(_GROUP_ROLE, item.group)
            lst.addItem(it)
            it.setHidden(item.group in folded)
        lst.doItemsLayout()                    # 先排好才有捲動範圍，停留在原本的位置
        lst.verticalScrollBar().setValue(scroll)
        lst.blockSignals(False)
        self.step2_lbl.setText(f'② 選擇要插入 {page_code(cur)} 的圖面')
        self.fold_btn.setText('全部展開' if folded else '全部收合')
        n = sum(bool(m.missing) for m in marks.values())
        self.place_missing_btn.setVisible(n > 0)
        self.place_missing_btn.setText(f'＋ 勾選有缺失但未出圖的圖面（{n} 張）')

    def _drawing_marks(self, catalog) -> dict:
        if self._plan is None:
            return {}
        return drawing_marks(catalog, self._plan, (self._cad_source or {}).get('annotations') or [],
                             span_count=int(self._context.get('span_count') or 1), parts=tuple(getattr(self, '_plan_parts', ())))

    @staticmethod
    def _missing_color() -> str:
        return '#f87171' if theme.is_dark() else '#b91c1c'

    @staticmethod
    def _mark_text(mark, placed: bool) -> str:
        """●＝說明寫在這張（或建議勾選）；○＝說明在其他圖面，這張是另一種選擇或只畫範圍。"""
        if mark is None:
            return ''
        if mark.missing:
            return f'　● {numbers_text(mark.missing)} 未出圖'
        if mark.text:
            return f'　{"●" if placed else "○"} {numbers_text(mark.text)}'
        return f'　○ {numbers_text(mark.area)} 僅範圍' if mark.area else ''

    @staticmethod
    def _mark_tip(mark, placed: bool) -> str:
        def rows(anns):
            return [f'{a.target_no or "未編號"}　{" ".join((a.location_text or a.component_code).split())}　{a.texts()[0]}' for a in anns[:12]] + (
                [f'…共 {len(anns)} 處'] if len(anns) > 12 else [])
        head = '這張圖面的缺失' if placed else '這些缺失也可以改放這張圖面'
        out = []
        for title, anns in (('尚未出圖，請勾選這張圖面', mark.missing), (head, [a for a in mark.text if a not in mark.missing]),
                            ('只畫範圍，說明寫在下構平面圖', mark.area)):
            if anns:
                out += [f'【{title}】', *rows(anns)]
        return '\n'.join(out)

    def place_missing_drawings(self):
        """一次插入所有「有缺失但未出圖」的圖面。"""
        catalog = self._catalog()
        marks = self._drawing_marks(catalog)
        items = [x for x in catalog if x.key in marks and marks[x.key].missing]
        if not items:
            return
        added = place_drawings(self._plan, items, self._page, context=self._place_context(), rotation_of=self._drawn_rotation)
        for x in items:
            self._folds[x.group] = False
        self._after_page_content_changed()
        theme.show_toast(self.window(), f'✓ 已插入 {len(items)} 張圖面' + (f'，並新增 {len(added)} 張圖頁' if added else ''), kind='success')

    def _folded_groups(self, catalog) -> set[str]:
        """收合的分類。三跨以上時預設只展開目前圖頁用到的橋跨（都沒有則第 1 跨），手動展開／收合者優先。"""
        spans = [span_group_label(i, n) for n in (max(1, int(self._context.get('span_count') or 1)),) for i in range(1, n + 1)]
        auto: set[str] = set()
        if len(spans) >= 3:
            used = {x.group for x in catalog if x.group in spans and item_placement(self._plan, x) == self._page}
            auto = set(spans) - (used or {spans[0]})
        return {g for g in {x.group for x in catalog} if self._folds.get(g, g in auto)}

    def _toggle_all_groups(self):
        catalog = self._catalog()
        fold = not self._folded_groups(catalog)
        self._folds = {x.group: fold for x in catalog}
        self._rebuild_list_quietly()

    def _rebuild_list_quietly(self):
        was, self._syncing = self._syncing, True
        try:
            self._rebuild_drawing_list()
        finally:
            self._syncing = was

    def _item_by_key(self, key: str) -> DrawingItem | None:
        return next((x for x in self._catalog() if x.key == key), None)

    def _on_drawing_item_clicked(self, it: QListWidgetItem):
        """點一下圖面清單整列（含文字）即切換勾選；點分類標題列則展開／收合。"""
        group = str(it.data(_GROUP_ROLE) or '')
        if not it.data(Qt.ItemDataRole.UserRole):
            self._folds[group] = not it.text().startswith('▸')
            self._rebuild_list_quietly()
            return
        self._folds[group] = False              # 正在勾選的分類維持展開
        it.setCheckState(Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)

    def _on_drawing_item_changed(self, it: QListWidgetItem):
        if self._syncing:
            return
        item = self._item_by_key(str(it.data(Qt.ItemDataRole.UserRole) or ''))
        if item is None:
            return
        if it.checkState() == Qt.CheckState.Checked:
            prev = item_placement(self._plan, item)
            blk = place_drawing(self._plan, item, self._page, context=self._place_context(), rotation=self._drawn_rotation(item))
            if prev is not None and prev != self._page:
                unconfirm_page(self._plan, prev)
            self._selected_id = blk.id
        else:
            remove_drawing(self._plan, item)
        self._after_page_content_changed()

    def _drawn_rotation(self, item: DrawingItem) -> int | None:
        """這張平面圖在製圖區目前的方向；非平面圖或沒有製圖區資料＝None。"""
        of = getattr(self, 'plan_rotation_of', None)
        if of is None or item.kind not in ROTATABLE_KINDS:
            return None
        full = item.kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL)
        part = item.out_group if item.out_group in PLAN_PARTS else ''
        return of(plan_flow_key(item.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL), part, 0 if full else max(1, item.ref)))
