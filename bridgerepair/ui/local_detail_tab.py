"""製圖區的局部斷面圖：選項、位置、文字與出圖內容。"""
from __future__ import annotations

from ..core.annotation_wraps import wrap_side_labels
from ..core.local_detail import (
    annotation_bends, annotation_slab_width, apply_detail_texts, available_details, build_local_detail, DEFAULT_BEND_CM,
    detail_title, KEY_COMBO, KEY_DIA_END, KEY_DIA_MID, KEY_GIRDER, KEY_RAIL, KEY_SLAB, label_names, note_with_sizes,
    POSITIONS, rail_segments, resolve_repair,
)
from ..core.section import SectionModel
from ..core.sheet_layout import BLOCK_SECTION_DETAIL


class LocalDetailMixin:
    """局部斷面圖。"""

    def _on_local_mode_changed(self):
        is_full = self.local_mode_box.currentData() == 'full_sec'
        self.local_stack.setCurrentIndex(1 if is_full else 0)
        self.local_pick_bar.setVisible(not is_full)
        self.local_hint_lbl.setVisible(not is_full)
        self.abut_status_lbl.setVisible(is_full)

    def _sync_local_detail_options_for_model(self, model: SectionModel):
        """依基本資料增減局部斷面選項（板橋／箱涵無主梁與橫隔梁；無中間隔梁只留端隔梁；舊式穿透式護欄無護欄圖）。"""
        if not hasattr(self, '_local_detail_chks'):
            return
        avail = available_details(model, self._plan_model)
        for dk, cb in self._local_detail_chks.items():
            on = dk in avail
            for w in (cb, self._local_pos_boxes.get(dk), self._local_bend_spins.get(dk), self._local_extra.get(dk),
                      self._local_extra.get(dk + ':hint'), self._local_extra.get(dk + ':ok'), self._local_extra.get(dk + ':txt'), self._local_src_lbls.get(dk)):
                if w is not None:
                    w.setVisible(on)
        self._sync_local_ticks()
        self._refresh_local_details()

    def _sync_local_ticks(self):
        """勾選狀態＝該圖是否已插入圖頁（與出圖排版的清單一致）。"""
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        placed = plan.placed_details() if plan is not None else set()
        for dk, cb in self._local_detail_chks.items():
            cb.blockSignals(True)
            cb.setChecked(dk in placed and not cb.isHidden())
            cb.blockSignals(False)

    def _on_local_detail_ticked(self, key: str, on: bool):
        if self.layout_composer.plan() is not None:
            self.layout_composer.place_local_detail(key, on)
            self._drop_merged_rail()
        self._refresh_local_details()

    def _on_local_merge_toggled(self, *_):
        self._drop_merged_rail()
        self._on_local_detail_toggled()

    def _drop_merged_rail(self):
        """護欄已併入橋面板懸臂端圖時，不另外出一張護欄圖。"""
        if self.local_merge_chk.isChecked() and self._local_detail_on(KEY_SLAB) and self.layout_composer.plan() is not None:
            self.layout_composer.place_local_detail(KEY_RAIL, False)

    def _local_detail_on(self, key: str) -> bool:
        """這張局部斷面是否輸出。"""
        cb = self._local_detail_chks[key]
        return cb.isChecked() and not cb.isHidden()

    def _on_local_position_picked(self, key: str):
        self._local_positions[key] = str(self._local_pos_boxes[key].currentData())
        self._on_local_detail_toggled()

    def _on_local_bend_changed(self, key: str):
        self._local_bends[key] = int(self._local_bend_spins[key].value())
        self._on_local_detail_toggled()

    def _on_rail_segment_clicked(self, seg_id: str):
        cur = self._local_rail_picks
        cur.remove(seg_id) if seg_id in cur else cur.append(seg_id)
        self._show_rail_picks()

    def _show_rail_picks(self):
        """標示已點選的線段；與已確認範圍不同時才可按「確認範圍」。"""
        valid = {s.id for s in rail_segments(self._model)}
        picks, done = set(self._local_rail_picks) & valid, set(self._local_rail_segments) & valid
        self.local_detail_canvas.set_pending_segments(picks if picks != done else ())
        self.local_rail_ok_btn.setEnabled(picks != done)
        self.local_rail_ok_btn.setText(f'確認範圍（{len(picks)} 段）' if picks != done else '確認範圍')

    def _set_rail_segments(self, ids: list[str]):
        self._local_rail_segments, self._local_rail_picks = list(ids), list(ids)
        self._on_local_detail_toggled()

    def _refresh_local_details(self):
        """依目前設定與平面圖標註的彎折長度重畫局部斷面圖，並讓位置／長度欄位顯示實際採用值。"""
        if not hasattr(self, '_local_src_lbls') or not hasattr(self, 'local_detail_canvas'):
            return
        plan = self._plan_model
        bends = annotation_bends(self._annotations, plan)
        for key, box in self._local_pos_boxes.items():
            ann = bends.get(key)
            sp = self._local_bend_spins[key]
            own = self._local_bends.get(key) or DEFAULT_BEND_CM[key]
            pos, left, right = resolve_repair(key, self._local_positions.get(key, ''), own, ann)
            box.setCurrentIndex(max(0, box.findData(pos)))
            sp.blockSignals(True)
            sp.setValue(int(round(max(ann) * 100)) if ann else own)
            sp.blockSignals(False)
            sp.setEnabled(ann is None and pos != 'bottom')
            sp.setToolTip('平面圖標註已設定 90° 轉折，依標註長度繪製' if ann else '修補範圍轉折到側面的長度')
            lb = self._local_src_lbls.get(key)
            if lb is not None:
                names = wrap_side_labels(key in (KEY_DIA_END, KEY_DIA_MID))
                parts = [f'{n} {v * 100:g}' for n, v in zip(names, (left, right)) if v > 0]
                lb.setText(f'依標註：{"、".join(parts)} cm' if (ann and parts) else ('依標註' if ann else ''))
        merged = self.local_merge_chk.isChecked() and self._local_detail_on(KEY_SLAB)
        rail_cb = self._local_detail_chks[KEY_RAIL]
        rail_cb.setEnabled(not merged or rail_cb.isChecked())
        titles = {}
        for key, cb in self._local_detail_chks.items():
            cb.setText(detail_title(key, steel=bool(self._model is not None and self._model.is_steel), merged=self.local_merge_chk.isChecked()))
            if not cb.isHidden() and not (key == KEY_RAIL and merged):
                titles[key] = cb.text()
        if hasattr(self, 'layout_composer'):
            self.layout_composer.set_local_details(titles)
        self._local_detail_chks[KEY_RAIL].setToolTip('已併入橋面板懸臂端圖' if merged else '')
        out = []
        texts = self._local_detail_texts()
        for key in self._local_detail_chks:
            d = self._build_local_drawing(key) if self._local_detail_on(key) else None
            if d is not None:
                out.append(apply_detail_texts(d, texts.get(key, {})))
        self._local_texts_shown = texts
        self._local_offsets_shown = self._local_text_offsets(out)
        self.local_detail_canvas.set_drawings(out, self._local_offsets_shown)
        self._show_rail_picks()

    def _local_text_offsets(self, drawings) -> dict[str, dict]:
        """各局部斷面圖文字的偏移（斷面的 m）；與出圖排版的「微調內容」共用同一份位置。"""
        from ..core.cad.view_details import local_detail_block_mag
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        out = {}
        for d in drawings if plan is not None else ():
            blk = plan.detail_block(d.key)
            keys = {k for g in d.text_keys() for k in g}
            if blk is not None and any(k in blk.tweaks for k in keys):
                mag = local_detail_block_mag(d, blk, plan.k)
                out[d.key] = {k: (float(t.get('dx') or 0.0) / mag, float(t.get('dy') or 0.0) / mag)
                              for k, t in blk.tweaks.items() if k in keys and (t.get('dx') or t.get('dy'))}
        return out

    def _on_local_text_moved(self, key: str, text: str, x: float, y: float):
        from ..core.cad.view_details import local_detail_block_mag
        plan = self.layout_composer.plan()
        blk = plan.detail_block(key)
        d = next((d for d in self.local_detail_canvas.drawings() if d.key == key), None)
        if blk is None or d is None:
            return
        mag = local_detail_block_mag(d, blk, plan.k)
        blk.set_tweak(text, dx=x * mag, dy=y * mag)
        self.layout_composer._tweak_changed(blk)
        self._refresh_local_details()

    def _on_local_text_reset(self, key: str, text: str):
        blk = self.layout_composer.plan().detail_block(key)
        if blk is None:
            return
        for k in [text] if text else list(self.local_detail_canvas._offsets.get(key, {})):
            blk.set_tweak(k, dx=0.0, dy=0.0)
        self.layout_composer._tweak_changed(blk)
        self._refresh_local_details()

    def _build_local_drawing(self, key: str):
        """依目前設定產生一張局部斷面圖（文字為預設）。"""
        return build_local_detail(
            key, self._model, self._plan_model, position=self._local_positions.get(key, ''), bend_cm=self._local_bends.get(key, 0),
            ann_bend=annotation_bends(self._annotations, self._plan_model).get(key), rail_selected=self._local_rail_segments,
            merge_railing=self.local_merge_chk.isChecked(), slab_width=annotation_slab_width(self._annotations, self._plan_model),
            combo=self._combo_settings() if key == KEY_COMBO else None)

    def _combo_settings(self) -> dict:
        bends = annotation_bends(self._annotations, self._plan_model)
        return {k: (self._local_positions.get(k, ''), self._local_bends.get(k, 0), bends.get(k)) for k in (KEY_GIRDER, KEY_SLAB)}

    def _local_detail_texts(self) -> dict[str, dict]:
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        return {k: plan.detail_text_of(k) for k in self._local_detail_chks} if plan is not None else {}

    def edit_detail_text(self, key: str):
        """編輯局部斷面圖（或排版頁的主梁、橋面板修復示意圖）的圖名、註解與構件名稱。"""
        from ..core.annotations import sync_detail_wrap_heights_cm
        from ..core.cad.view_section import section_detail_note, SECTION_DETAIL_TITLE
        from .detail_text_dialog import DetailTextDialog
        plan = self.layout_composer.plan()
        if key == BLOCK_SECTION_DETAIL:
            hs = sync_detail_wrap_heights_cm(self._annotations, plan.detail_h_girder_cm, plan.detail_h_slab_cm)
            default = {'title': SECTION_DETAIL_TITLE, 'note': section_detail_note(*hs), 'labels': {}}
        else:
            d = self._build_local_drawing(key)
            if d is None:
                return
            default = {'title': d.title, 'note': d.note, 'labels': {n: n for n in label_names(d)}}
        own = plan.detail_text_of(key)
        current = {'title': own.get('title') or default['title'], 'note': note_with_sizes(own, default['note']),
                   'labels': {**default['labels'], **{k: v for k, v in (own.get('labels') or {}).items() if k in default['labels']}}}
        dlg = DetailTextDialog(default, current, self)
        if not dlg.exec():
            return
        new = dlg.result_texts()
        kept = {k: v for k, v in (own.get('labels') or {}).items() if k not in default['labels']}     # 目前沒畫出的構件名稱保留
        if kept:
            new['labels'] = {**kept, **new.get('labels', {})}
        plan.set_detail_text(key, new)
        blk = plan.detail_block(key)
        if blk is not None:
            self.layout_composer._mark_page_changed(blk.page)
        self.layout_composer._sync_block_inspector()
        self._on_local_detail_toggled()

    def _on_local_detail_toggled(self, *_):
        self._refresh_local_details()
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        if plan is None:
            return
        plan.detail_h_girder_cm = self._local_bends.get(KEY_GIRDER) or DEFAULT_BEND_CM[KEY_GIRDER]
        plan.detail_h_slab_cm = self._local_bends.get(KEY_SLAB) or DEFAULT_BEND_CM[KEY_SLAB]
        plan.detail_bend_cm = {k: v for k, v in self._local_bends.items() if k in (KEY_DIA_END, KEY_DIA_MID)}
        plan.detail_positions = dict(self._local_positions)
        plan.detail_rail_segments = list(self._local_rail_segments)
        plan.detail_merge_railing = self.local_merge_chk.isChecked()
        self.layout_composer._rebuild_drawing_list()
        self.layout_composer._schedule_cad_preview()
        self.layout_changed.emit(plan)

    def _load_local_detail_settings(self, plan):
        """讀檔後把排版檔內的局部斷面設定帶回畫面。"""
        self._sync_local_ticks()
        self._local_positions = {k: v for k, v in plan.detail_positions.items()
                                 if v in [p for p, _l in POSITIONS.get(k, ())]}
        self._local_bends = {**plan.detail_bend_cm, KEY_GIRDER: plan.detail_h_girder_cm, KEY_SLAB: plan.detail_h_slab_cm}
        self._local_rail_segments = list(plan.detail_rail_segments)
        self._local_rail_picks = list(plan.detail_rail_segments)
        self.local_merge_chk.blockSignals(True)
        self.local_merge_chk.setChecked(plan.detail_merge_railing)
        self.local_merge_chk.blockSignals(False)
        self._refresh_local_details()
