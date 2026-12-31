"""出圖排版的圖塊編輯：引線與內容微調、還原、屬性列與右鍵選單。"""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QVBoxLayout

from ..core.cad.callouts import callout_offsets
from ..core.cad.tweaks import can_tweak, hidden_dims
from ..core.leader_layout import AUTO_SIDE, leader_pos, TIP_ARROW, TIP_DOT, TIP_NAMES
from ..core.sheet_layout import (
    BLOCK_LOCAL_DETAIL, BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO, BLOCK_QTY_TABLE, BLOCK_SECTION_DETAIL, LayoutBlock,
    LOCAL_DETAIL_BY_REF, page_code, ROTATABLE_KINDS, unconfirm_page,
)
from ..core.layout_catalog import default_scale_y
from ..core.layout_arrange import rearrange_page_photos, swap_adjacent_photo
from .wheel_guard import WheelSafeCombo

MIN_BLOCK_SCALE = 0.2         # DXF 縮放下限
NTS_KINDS = (BLOCK_LOCAL_DETAIL, BLOCK_SECTION_DETAIL, BLOCK_QTY_TABLE)


class LayoutBlocksMixin:
    """選取圖塊的編輯。"""

    def _build_block_inspector(self, right):
        """底部區塊屬性微調條：位置、旋轉 90°、出圖勾選、個別縮放與輸出標題。"""
        # ── 底部區塊屬性微調條（含旋轉 90°）──
        bot = QFrame()
        bot.setStyleSheet('QFrame{background:rgba(148,163,184,0.10); border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        bot_v = QVBoxLayout(bot)
        bot_v.setContentsMargins(6, 4, 6, 4)
        bot_v.setSpacing(3)
        b1 = QHBoxLayout()
        b1.setSpacing(5)
        b1.addWidget(QLabel('區塊：'))
        self.block_box = WheelSafeCombo()
        self.block_box.setMinimumWidth(150)
        self.block_box.currentIndexChanged.connect(self._on_block_box_changed)
        b1.addWidget(self.block_box, 1)
        bot_v.addLayout(b1)
        bl = QHBoxLayout()
        bl.setSpacing(5)
        bot_v.addLayout(bl)

        bl.addWidget(QLabel('X:'))
        self.x_spin = self._make_spin(-50.0, 250.0)
        self.x_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.x_spin)

        bl.addWidget(QLabel('Y:'))
        self.y_spin = self._make_spin(-50.0, 250.0)
        self.y_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.y_spin)

        bl.addWidget(QLabel('頁：'))
        self.block_page_box = WheelSafeCombo()
        self.block_page_box.currentIndexChanged.connect(self._on_block_page_changed)
        bl.addWidget(self.block_page_box)

        self.rotate_btn = QPushButton('↻ 旋轉 90°')
        self.rotate_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.rotate_btn.setToolTip('旋轉平面圖方向（0° → 90° → 180° → 270°），方便橫向或直向排版')
        self.rotate_btn.clicked.connect(self.rotate_selected_block)
        bl.addWidget(self.rotate_btn)

        self.tweak_btn = QPushButton('✥ 微調內容')
        self.tweak_btn.setCheckable(True)
        self.tweak_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;} QPushButton:checked{background:#ea580c; color:white;}')
        self.tweak_btn.setToolTip('移動選取圖塊裡的文字、尺寸線與圖形，或連點文字調整斷句（需開啟 CAD 實圖預覽）')
        self.tweak_btn.toggled.connect(self.set_tweaking)
        bl.addWidget(self.tweak_btn)

        self.restore_btn = QPushButton('↺ 還原圖塊')
        self.restore_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.restore_btn.setToolTip('微調後不滿意時，把選取的圖塊（或本頁全部圖塊）還原成預設；圖塊在圖頁上的位置、方向與圖名不變，可按 Ctrl+Z 復原')
        self.restore_btn.clicked.connect(self._show_restore_menu)
        bl.addWidget(self.restore_btn)

        self.visible_chk = QCheckBox('出圖')
        self.visible_chk.setChecked(True)
        self.visible_chk.toggled.connect(self._on_visible_toggled)
        bl.addWidget(self.visible_chk)
        bl.addStretch(1)

        # 單一圖說個別縮放比例 ＋ 長橋平面圖非等比縮放（寬倍率 X / 長倍率 Y）
        sc_row = QHBoxLayout()
        sc_row.setSpacing(5)
        sc_row.addWidget(QLabel('圖說比例:'))
        self.block_scale_spin = self._make_scale_spin(1.0)
        self.block_scale_spin.setToolTip('針對目前選取的單一圖說個別放大／縮小（文字維持固定圖紙字高，不隨圖放大）')
        self.block_scale_spin.valueChanged.connect(self._on_block_scale_edited)
        sc_row.addWidget(self.block_scale_spin)

        self.sx_lbl = QLabel('寬倍率:')
        self.sx_spin = self._make_scale_spin(1.0)
        self.sx_spin.setToolTip('長橋平面圖自訂寬度倍率（寬≠長時，CAD 圖名自動標示 N.T.S.）')
        self.sx_spin.valueChanged.connect(self._on_block_scale_edited)
        self.sy_lbl = QLabel('長倍率:')
        self.sy_spin = self._make_scale_spin(1.0)
        self.sy_spin.setToolTip('長橋平面圖自訂長度倍率（例：長橋設 0.50x 縮短跨長、寬設 1.50x 放大寬度）')
        self.sy_spin.valueChanged.connect(self._on_block_scale_edited)
        sc_row.addWidget(self.sx_lbl)
        sc_row.addWidget(self.sx_spin)
        sc_row.addWidget(self.sy_lbl)
        sc_row.addWidget(self.sy_spin)
        sc_row.addWidget(QLabel('圖名:'))
        self.block_title_edit = QLineEdit()
        self.block_title_edit.setPlaceholderText('系統預設圖名')
        self.block_title_edit.setToolTip('目前選取圖面的 CAD 輸出圖名，可直接修改；全部刪除則恢復系統預設圖名')
        self.block_title_edit.editingFinished.connect(self._on_block_title_edited)
        sc_row.addWidget(self.block_title_edit, 1)
        bot_v.addLayout(sc_row)
        right.addWidget(bot)
        self.inspector = bot

    def _on_callout_moved(self, rec: dict, dx: float, dy: float):
        """拖曳引線文字：同一張圖的其他說明先固定在目前位置，避免跟著跳動。"""
        moves = []
        for c in self.canvas._callouts:
            if c is not rec and (c['batch'] != rec['batch'] or c['pinned']):
                continue
            side, nx, ny = callout_offsets(c, *((dx, dy) if c is rec else (0.0, 0.0)))
            moves.append({'ids': c['ids'], 'horiz': c['horiz'], 'side': side, 'dx': nx, 'dy': ny, 'pin': True, 'done': c is rec})
        self.leaders_moved.emit(moves)

    def _reset_callouts(self, recs: list[dict]):
        self.leaders_moved.emit([{'ids': c['ids'], 'horiz': c['horiz'], 'side': AUTO_SIDE if c['horiz'] else 'right',
                                  'dx': 0.0, 'dy': 0.0, 'pin': False, 'done': False} for c in recs])

    # ------------------------------------------------------------ 微調圖塊內容
    def set_tweaking(self, on: bool):
        """進入或結束「微調內容」：拖曳選取圖塊裡的文字與圖形。"""
        blk = self._selected_block()
        on = bool(on and can_tweak(blk) and blk.visible and blk.page == self._page)
        self.tweak_btn.blockSignals(True)
        self.tweak_btn.setChecked(on)
        self.tweak_btn.blockSignals(False)
        if on == bool(self.canvas.edit_block_id()) and (not on or self.canvas.edit_block_id() == blk.id):
            return
        self.canvas.set_edit_block(blk.id if on else '')
        if on:
            self.canvas.setFocus()
            if self.live_cad_chk.isChecked():
                self.refresh_cad_preview()
            else:
                self.live_cad_chk.setChecked(True)      # 需要實圖才看得到內容；開啟時即重畫

    def _tweak_changed(self, blk: LayoutBlock):
        self._mark_page_changed(blk.page)
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _edit_block(self) -> LayoutBlock | None:
        return next((b for b in self._plan.blocks if b.id == self.canvas.edit_block_id()), None)

    def _on_element_moved(self, key: str, dx: float, dy: float):
        blk = self._edit_block()
        if blk is None:
            return
        old = blk.tweaks.get(key, {})
        blk.set_tweak(key, dx=float(old.get('dx') or 0.0) + dx / self._plan.k, dy=float(old.get('dy') or 0.0) + dy / self._plan.k)
        self._tweak_changed(blk)

    def _ask_breaks(self, text: str, auto: str, hint: str = '') -> str | None:
        from .text_break_dialog import TextBreakDialog
        dlg = TextBreakDialog(text, auto, hint=hint, parent=self)
        return dlg.text() if dlg.exec() else None

    def edit_element_breaks(self, key: str):
        blk, el = self._edit_block(), self.canvas.element(key)
        if blk is None or el is None or not el['text']:
            return
        new = self._ask_breaks(el['text'], el['base'], '圖名、註解的內容請用「編輯文字」或下方「圖名」欄修改。' if key == 'title' or key.startswith('note') else '')
        if new is None:
            return
        blk.set_tweak(key, text=new, base=el['base'] if new else '')
        self._tweak_changed(blk)

    def edit_callout_breaks(self, rec: dict):
        blk = next((b for b in self._plan.blocks if b.id == rec.get('blk')), None)
        if blk is None:
            QMessageBox.information(self, '調整斷句', '這則引線由平面圖與側視圖合併標註，無法在這裡調整斷句，請在備註視窗的各欄位內換行。')
            return
        key = f'c:{rec["key"]}'
        new = self._ask_breaks(rec['text'], rec['auto'], '內容請在製圖區的備註視窗修改；之後內容有變時，只有該欄位恢復自動斷行。')
        if new is None:
            return
        blk.set_tweak(key, text=new, base=rec['base'] if new else '')
        self._tweak_changed(blk)

    def reset_tweaks(self, blk: LayoutBlock, key: str = ''):
        """恢復一項或整張圖的內容（位移與斷句）。"""
        blk.tweaks = {k: v for k, v in blk.tweaks.items() if key and k != key}
        self._tweak_changed(blk)

    # ------------------------------------------------------------ 還原圖塊
    def _moved_leaders(self, blocks: list[LayoutBlock]) -> list[dict]:
        """這些圖塊裡拖曳過位置的引線說明。"""
        if self._cad_timer.isActive():          # 剛改過、引線位置還沒重算
            self._cad_timer.stop()
            self.refresh_cad_preview()
        ids = {b.id for b in blocks}
        anns = {a.id: a for a in (self._cad_source or {}).get('annotations') or []}

        def moved(c: dict) -> bool:
            if c['pinned']:
                return True
            return any(i in anns and any(leader_pos(anns[i], c['horiz'])[1:]) for i in c['ids'])
        return [c for c in self.canvas._callouts if c.get('blk') in ids and moved(c)]

    def _scale_changed(self, blk: LayoutBlock) -> bool:
        return (blk.custom_scale, blk.scale_x, blk.scale_y) != (1.0, 1.0, default_scale_y(blk.kind, blk.height, self._plan.k))

    def restore_blocks(self, blocks: list[LayoutBlock], *, scale: bool = False):
        """還原微調：文字、尺寸線、圖形與引線文字的位置、斷句、刪除的尺寸；scale＝連同單塊比例與長寬倍率。"""
        if recs := self._moved_leaders(blocks):
            self._reset_callouts(recs)
        changed = False
        for b in blocks:
            if b.tweaks:
                b.tweaks, changed = {}, True
            if scale and self._scale_changed(b):
                b.custom_scale, b.scale_x, b.scale_y = 1.0, 1.0, default_scale_y(b.kind, b.height, self._plan.k)
                b.x, b.y = self._plan.clamp_into_frame(b, b.x, b.y)
                changed = True
        if changed:
            self._sync_block_inspector()
            self.canvas.update()
            self._tweak_changed(blocks[0])

    def _restore_menu(self):
        from PySide6.QtWidgets import QMenu
        menu, blk = QMenu(self), self._selected_block()
        if not can_tweak(blk):
            return menu
        page = [b for b in self._plan.blocks_on_page(blk.page) if b.visible and can_tweak(b)]
        edited = lambda blocks: bool(any(b.tweaks for b in blocks) or self._moved_leaders(blocks))
        own = edited([blk])
        for text, on, blocks, scale in (
                ('↺ 還原微調（文字、尺寸線、圖形、引線的位置與斷句，以及刪除的尺寸）', own, [blk], False),
                ('↺ 還原微調與比例（回到剛插入時的大小）', own or self._scale_changed(blk), [blk], True),
                (f'↺ 本頁全部圖塊還原微調（{len(page)} 張圖，比例不變）', edited(page), page, False)):
            menu.addAction(text, lambda _c=False, b=blocks, s=scale: self.restore_blocks(b, scale=s)).setEnabled(on)
        if not any(a.isEnabled() for a in menu.actions()):
            menu.addSeparator()
            menu.addAction('這張圖沒有微調過').setEnabled(False)
        return menu

    def _show_restore_menu(self):
        self._restore_menu().exec(self.restore_btn.mapToGlobal(self.restore_btn.rect().bottomLeft()))

    def delete_dim(self, key: str):
        """刪除一道尺寸（線與數字）；可用復原，或右鍵選單的「還原已刪除的尺寸」找回。"""
        blk, el = self._edit_block(), self.canvas.element(key)
        if blk is None or el is None or not el.get('hide'):
            return
        blk.set_tweak(el['hide'], hide=True)
        self._tweak_changed(blk)

    def restore_dims(self, blk: LayoutBlock):
        for key in hidden_dims(blk):
            blk.set_tweak(key, hide=False)
        self._tweak_changed(blk)

    def _add_restore_dims(self, menu, blk: LayoutBlock):
        if n := len(hidden_dims(blk)):
            menu.addAction(f'↺ 還原已刪除的尺寸（{n} 處）', lambda: self.restore_dims(blk))

    def _show_element_menu(self, global_pos, key: str):
        from PySide6.QtWidgets import QMenu
        blk = self._edit_block()
        if blk is None:
            return
        menu = QMenu(self)
        el = self.canvas.element(key) or {}
        if flip := el.get('flip'):
            menu.addAction(f'⇄ 尺寸線移到{flip[2]}', lambda: self._on_element_moved(key, flip[0], flip[1]))
        if el.get('text'):
            menu.addAction('↵ 調整斷句…', lambda: self.edit_element_breaks(key))
        if el.get('hide'):
            menu.addAction(f'🗑 刪除整排尺寸（{el["segments"]} 段）' if el.get('segments', 1) > 1 else '🗑 刪除這道尺寸', lambda: self.delete_dim(key))
        self._add_restore_dims(menu, blk)
        if key in blk.tweaks and any(n in blk.tweaks[key] for n in ('dx', 'dy', 'text')):
            menu.addAction('↺ 圖形恢復預設位置' if key == 'graphic' else '↺ 尺寸線恢復預設位置' if el.get('axis') else '↺ 這段文字恢復預設', lambda: self.reset_tweaks(blk, key))
        if blk.tweaks:
            menu.addAction('↺ 整張圖的內容恢復預設', lambda: self.restore_blocks([blk]))
        menu.addAction('✓ 結束微調', lambda: self.set_tweaking(False))
        menu.exec(global_pos)

    def _show_callout_menu(self, global_pos, rec: dict):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction('↵ 調整斷句…', lambda: self.edit_callout_breaks(rec))
        tip = TIP_DOT if rec.get('tip') == TIP_ARROW else TIP_ARROW
        menu.addAction(f'這則引線的端點改為 {TIP_NAMES[tip]}', lambda: self.leader_tip_changed.emit(rec['ids'], '' if tip == self._plan.leader_tip else tip))
        menu.addAction('↺ 這則引線文字恢復預設位置', lambda: self._reset_callouts([rec]))
        menu.addAction('↺ 這張圖的引線文字全部恢復預設位置',
                       lambda: self._reset_callouts([c for c in self.canvas._callouts if c['batch'] == rec['batch']]))
        menu.exec(global_pos)

    def _rebuild_block_combo(self):
        self.block_box.blockSignals(True)
        self.block_box.clear()
        for b in self._plan.blocks:
            tag = '' if b.visible else ' [隱藏]'
            rot = f' {b.rotation}°' if b.rotation else ''
            self.block_box.addItem(f'{b.label} ({page_code(b.page)}{rot}){tag}', b.id)
        idx = self.block_box.findData(self._selected_id)
        if idx >= 0:
            self.block_box.setCurrentIndex(idx)
        self.block_box.blockSignals(False)

    def _selected_block(self) -> LayoutBlock | None:
        return next((b for b in self._plan.blocks if b.id == self._selected_id), None)

    def _sync_block_inspector(self):
        blk = self._selected_block()
        if self.canvas.edit_block_id() and self.canvas.edit_block_id() != self._selected_id:
            self.set_tweaking(False)
        self._syncing = True
        try:
            has = blk is not None
            for w in (self.x_spin, self.y_spin, self.block_page_box, self.visible_chk):
                w.setEnabled(has)
            can_rot = bool(blk is not None and blk.kind in ROTATABLE_KINDS)
            can_scale = bool(blk is not None and blk.kind not in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES))
            self.rotate_btn.setEnabled(can_rot)
            self.tweak_btn.setEnabled(can_tweak(blk) and blk.visible)
            self.restore_btn.setEnabled(can_tweak(blk) and blk.visible)
            self.rotate_btn.setText(f'↻ 旋轉 ({blk.rotation}°)' if can_rot else '↻ 旋轉 90°')
            self.block_scale_spin.setEnabled(can_scale)
            self.block_title_edit.setEnabled(can_scale)
            if hasattr(self, '_quick_scale_btns'):
                cur_cs = float(getattr(blk, 'custom_scale', 1.0) or 1.0) if blk is not None else 1.0
                nts = blk is not None and blk.kind in NTS_KINDS
                for ratio, pb in self._quick_scale_btns.items():
                    sv = self._plan.scale / ratio
                    pb.setText(f'{sv:.3g}x' if nts else f'1:{ratio}')
                    pb.setToolTip(f'只把選取的圖塊改為 {pb.text()}（不影響整頁其他圖面與字高）')
                    pb.setEnabled(can_scale and MIN_BLOCK_SCALE <= sv <= 4.0)
                    pb.blockSignals(True)
                    pb.setChecked(can_scale and abs(cur_cs - sv) < 0.005)
                    pb.blockSignals(False)
                self.quick_rot_btn.setEnabled(can_rot)
                is_photo = bool(blk is not None and blk.kind == BLOCK_PHOTO)
                if hasattr(self, 'photo_swap_lbl'):
                    self.photo_swap_lbl.setVisible(is_photo)
                    for sb in self._photo_swap_btns.values():
                        sb.setVisible(is_photo)
                        sb.setEnabled(is_photo)
                if blk is not None:
                    self.quick_scale_lbl.setText(f'🎯 本塊（{blk.label}）比例:')
                else:
                    self.quick_scale_lbl.setText('🎯 本塊比例（不動整頁）:')
            for w in (self.sx_lbl, self.sx_spin, self.sy_lbl, self.sy_spin):
                w.setVisible(can_rot)
                w.setEnabled(can_rot)
            if blk is not None:
                idx = self.block_box.findData(blk.id)
                if idx >= 0:
                    self.block_box.setCurrentIndex(idx)
                self.x_spin.setValue(blk.x)
                self.y_spin.setValue(blk.y)
                self.block_scale_spin.setValue(float(getattr(blk, 'custom_scale', 1.0) or 1.0))
                self.sx_spin.setValue(float(getattr(blk, 'scale_x', 1.0) or 1.0))
                self.sy_spin.setValue(float(getattr(blk, 'scale_y', 1.0) or 1.0))
                self._show_block_title(blk)
                pidx = self.block_page_box.findData(blk.page)
                if pidx >= 0:
                    self.block_page_box.setCurrentIndex(pidx)
                self.visible_chk.setChecked(blk.visible)
        finally:
            self._syncing = False

    def rotate_selected_block(self):
        blk = self._selected_block()
        if blk is None or blk.kind not in ROTATABLE_KINDS:
            return
        blk.rotate_90()
        blk.x, blk.y = self._plan.clamp_into_frame(blk, blk.x, blk.y)
        self._mark_page_changed(blk.page)
        self._syncing = True
        try:
            self._rebuild_block_combo()
        finally:
            self._syncing = False
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _on_canvas_block_selected(self, block_id: str):
        self._selected_id = block_id
        self._sync_block_inspector()

    def _on_canvas_layout_changed(self):
        self._mark_page_changed()
        self._sync_block_inspector()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _on_block_box_changed(self, _idx: int):
        if self._syncing:
            return
        bid = str(self.block_box.currentData() or '')
        self._selected_id = bid
        blk = self._selected_block()
        if blk is not None and blk.page != self._page:
            self._select_page(blk.page)
            return
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()

    def _on_coord_edited(self, *_):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.x, blk.y = self._plan.clamp_into_frame(blk, self.x_spin.value(), self.y_spin.value())
        self._mark_page_changed(blk.page)
        if abs(blk.x - self.x_spin.value()) > 0.005 or abs(blk.y - self.y_spin.value()) > 0.005:
            self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _on_block_page_changed(self, _idx: int):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        new_p = max(0, int(self.block_page_box.currentData() or 0))
        if new_p == blk.page:
            return
        unconfirm_page(self._plan, blk.page)
        unconfirm_page(self._plan, new_p)
        blk.page = new_p
        self._page = new_p
        self._after_page_content_changed()

    def _on_visible_toggled(self, checked: bool):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.visible = bool(checked)
        unconfirm_page(self._plan, blk.page)
        self._after_page_content_changed()

    def set_selected_block_scale(self, value: float):
        """一鍵設定目前選取圖塊的個別比例（不影響整頁其他圖面）。"""
        blk = self._selected_block()
        if blk is None or blk.kind in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES):
            return
        self.block_scale_spin.setValue(round(float(value), 3))
        self._sync_block_inspector()

    def rearrange_current_page_photos(self):
        """依預設照片網格重新排列目前圖頁的照片（補齊照片後消除重疊，不動非照片區塊）。"""
        if not rearrange_page_photos(self._plan, self._page):
            return
        self._mark_page_changed(self._page)
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def swap_selected_photo(self, direction: str) -> bool:
        """將目前選取照片與上／下／左／右相鄰照片互換位置。"""
        blk = self._selected_block()
        if blk is None or blk.kind != BLOCK_PHOTO:
            return False
        swapped_id = swap_adjacent_photo(self._plan, blk.id, direction)
        if swapped_id is None:
            return False
        self._mark_page_changed(blk.page)
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)
        return True

    @staticmethod
    def _detail_key(blk) -> str:
        """局部斷面類圖面的文字鍵；其他圖面為空字串。"""
        if blk is None:
            return ''
        if blk.kind == BLOCK_LOCAL_DETAIL:
            return LOCAL_DETAIL_BY_REF.get(blk.ref_no, ('', ''))[0]
        return BLOCK_SECTION_DETAIL if blk.kind == BLOCK_SECTION_DETAIL else ''

    def _on_block_double_clicked(self, block_id: str):
        key = self._detail_key(next((b for b in self._plan.blocks if b.id == block_id), None))
        if key:
            self.detail_text_requested.emit(key)
        elif (blk := self._selected_block()) is not None and blk.id == block_id and blk.kind == BLOCK_QTY_TABLE:
            self.edit_qty_table()
        else:
            self.set_tweaking(True)

    def _show_block_context_menu(self, global_pos, block_id: str):
        from PySide6.QtWidgets import QMenu
        blk = self._selected_block()
        if blk is None or blk.id != block_id:
            return
        menu = QMenu(self)
        can_scale = blk.kind not in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES)
        if can_scale:
            cur = float(getattr(blk, 'custom_scale', 1.0) or 1.0)
            nts = blk.kind in NTS_KINDS
            sm = menu.addMenu(f'🎯 單塊比例（目前 {f"{cur:g}x" if nts else f"1:{round(self._plan.scale / cur)}"}）')
            for pb in self._quick_scale_btns.values():
                act = sm.addAction(pb.text(), pb.click)
                act.setCheckable(True)
                act.setChecked(pb.isChecked())
                act.setEnabled(pb.isEnabled())
        if blk.kind == BLOCK_PHOTO:
            menu.addAction('🔗 對應缺失編號…', lambda: self.open_photo_links(blk.photo_filename))
            swm = menu.addMenu('📷 與相鄰照片互換')
            swm.addAction('⬅ 與左側照片互換', lambda: self.swap_selected_photo('left'))
            swm.addAction('➡ 與右側照片互換', lambda: self.swap_selected_photo('right'))
            swm.addAction('⬆ 與上方照片互換', lambda: self.swap_selected_photo('up'))
            swm.addAction('⬇ 與下方照片互換', lambda: self.swap_selected_photo('down'))
            menu.addAction('📐 重排本頁照片（預設網格）', self.rearrange_current_page_photos)
        if blk.kind == BLOCK_QTY_TABLE:
            menu.addAction('✏ 編輯統計表…', self.edit_qty_table)
        if key := self._detail_key(blk):
            menu.addAction('✏ 編輯文字（圖名、註解、構件名稱）', lambda: self.detail_text_requested.emit(key))
        if can_tweak(blk):
            menu.addAction('✥ 微調內容（移動文字與圖形、斷句）', lambda: self.set_tweaking(True))
            self._add_restore_dims(menu, blk)
            restore = self._restore_menu()
            restore.setTitle('↺ 還原圖塊')
            menu.addMenu(restore)
        if blk.kind in ROTATABLE_KINDS:
            menu.addAction(f'↻ 旋轉 90°（目前 {blk.rotation}°）', self.rotate_selected_block)
        menu.addSeparator()
        menu.addAction('👁 隱藏此區塊（不出圖）', lambda: self.visible_chk.setChecked(False))
        menu.exec(global_pos)

    def _on_block_scale_edited(self, *_):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.custom_scale = round(float(self.block_scale_spin.value() or 1.0), 3)
        if blk.kind in ROTATABLE_KINDS:
            blk.scale_x = round(float(self.sx_spin.value() or 1.0), 3)
            blk.scale_y = round(float(self.sy_spin.value() or 1.0), 3)
        blk.x, blk.y = self._plan.clamp_into_frame(blk, blk.x, blk.y)
        self._mark_page_changed(blk.page)
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _show_block_title(self, blk: LayoutBlock):
        """圖名欄顯示實際輸出的圖名（自訂或系統預設）；預設圖名不存檔，橋名、跨別等變更後仍自動更新。"""
        self._shown_title = blk.custom_title or self._default_titles.get(blk.id, '')
        self.block_title_edit.setText(self._shown_title)
        self.block_title_edit.setCursorPosition(0)

    def _update_default_titles(self, drawn: dict[str, str]):
        """圖面重畫後，記下各圖塊的系統預設圖名並更新圖名欄（正在輸入時不覆蓋）。"""
        own = {b.id for b in self._plan.blocks if b.custom_title or (self._detail_key(b) and self._plan.detail_text_of(self._detail_key(b)).get('title'))}
        self._default_titles.update({i: t for i, t in drawn.items() if i not in own})
        blk = self._selected_block()
        if blk is not None and not self.block_title_edit.isModified():
            self._show_block_title(blk)

    def _on_block_title_edited(self):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        new_t = self.block_title_edit.text().strip()
        if new_t == self._shown_title and new_t:
            self.block_title_edit.setModified(False)
            return
        if new_t == self._default_titles.get(blk.id):           # 改回與預設相同＝不自訂
            new_t = ''
        if new_t == blk.custom_title:
            self._show_block_title(blk)
            return
        if key := self._detail_key(blk):
            old = {k: v for k, v in self._plan.detail_text_of(key).items() if k != 'title'}
            self._plan.set_detail_text(key, {**old, **({'title': new_t} if new_t else {})})
        blk.custom_title = new_t
        self._show_block_title(blk)
        self._mark_page_changed(blk.page)
        self.canvas.update()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)
