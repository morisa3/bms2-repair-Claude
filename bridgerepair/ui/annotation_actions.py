"""製圖區缺失標註的編輯功能（由 section_diagram.py 拆出）：標註工具列、新增／帶入／刪除／複製、
鏡像、引線合併、延伸線、復原／重做、屬性微調列與備註視窗。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import QMenu

from ..core.annotations import (
    BUILTIN_REPAIR_TYPES, DefectAnnotation, detect_plan_component, detect_upper_component, ExtensionLine, is_rail_inner,
    is_section_abut_group, menu_repair_types, next_annotation_id, next_target_no, normalize_repair_type, number_peers,
    PART_BOTTOM_SLAB, PIER_FACES, PIER_VIEWS, plan_part_of, PLAN_VIEWS, refresh_abut_group, REPAIR_TYPE_REBAR,
    shares_callout, side_note_on_plan, side_out_group, summary_text, synced_output_group, unit_of, VIEW_PLAN,
    VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
)
from ..core.repair_targets import extract_rebar_targets
from ..core.leader_layout import is_horizontal
from .annotation_note_dialog import AnnotationNoteDialog
from .annotation_inspector import AnnotationInspectorMixin
from .annotation_tools import AnnotationToolsMixin


class AnnotationActionsMixin(AnnotationInspectorMixin, AnnotationToolsMixin):
    """SectionDiagramWidget 的缺失標註編輯功能；共用的畫布、模型與狀態欄位由 SectionDiagramWidget 提供。"""

    # ── Undo / Redo ──────────────────────────────────────────────

    def _snapshot_annotations(self) -> tuple[list[DefectAnnotation], list[ExtensionLine]]:
        return ([replace(a) for a in self._annotations], [replace(ln) for ln in self._extension_lines])

    def _push_undo(self):
        self._undo_stack.append(self._snapshot_annotations())
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._refresh_undo_buttons()

    def _refresh_undo_buttons(self):
        if hasattr(self, 'ann_undo_btn'):
            self.ann_undo_btn.setEnabled(bool(self._undo_stack))
            self.ann_redo_btn.setEnabled(bool(self._redo_stack))

    def undo_annotations(self):
        self._step_history(self._undo_stack, self._redo_stack)

    def redo_annotations(self):
        self._step_history(self._redo_stack, self._undo_stack)

    def _step_history(self, source: list, other: list):
        if not source:
            return
        other.append(self._snapshot_annotations())
        self._annotations, self._extension_lines = source.pop()
        valid = {a.id for a in self._annotations}
        self._selected_ann_ids = [i for i in self._selected_ann_ids if i in valid]
        if self._selected_ann_id not in valid:
            self._selected_ann_id = self._selected_ann_ids[0] if self._selected_ann_ids else ''
        self._refresh_undo_buttons()
        self._annotations_edited()

    def _refresh_annotations(self):
        """標註內容或選取改變後，重畫各圖面並更新清單與編輯欄。"""
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()

    def _annotations_edited(self):
        self._refresh_annotations()
        self.annotations_changed.emit(list(self._annotations))

    def _fill_type_boxes(self):
        """依目前的樣態清單重填「新增種類」與「此筆種類」選單，保留原本的選擇。"""
        for box, with_unit in ((self.ann_type_box, True), (self.ann_kind_box, False)):
            cur = box.currentData()
            box.blockSignals(True)
            box.clear()
            for key, unit, short in menu_repair_types():
                unit_lbl = {'m2': 'm²', 'm3': 'm³', 'm': 'm 長'}.get(unit, unit)
                box.addItem(f'{short}（{unit_lbl}）' if with_unit else short, key)
            box.setCurrentIndex(max(0, box.findData(cur)))
            box.blockSignals(False)

    def _open_repair_types(self):
        from .repair_type_dialog import edit_repair_types
        edit_repair_types(str(self.ann_type_box.currentData() or ''), self)

    def refresh_repair_types(self):
        """樣態或預設文字更新後，重填選單並重畫引線說明；本橋已建檔時一併存檔。"""
        self._fill_type_boxes()
        self._refresh_annotations()
        if any(a.repair_type not in BUILTIN_REPAIR_TYPES for a in self._annotations):
            self.annotations_changed.emit(list(self._annotations))      # 自訂樣態的定義隨標註存檔

    def _refresh_ann_summary(self):
        self.ann_summary_lbl.setText(summary_text(self._annotations))
        self._refresh_ann_list()

    def _on_ann_list_toggled(self, on: bool):
        self.ann_list.setVisible(on)
        self._refresh_ann_list()

    def _refresh_ann_list(self):
        if self.ann_list_btn.isChecked():
            self.ann_list.set_annotations(self._annotations, self._ref_width_for_view)

    def goto_annotation(self, ann_id: str):
        """切換到標註所在的圖面（分頁、跨別／墩號、上下構、正背面、A1／A2）並選取。"""
        ann = next((a for a in self._annotations if a.id == ann_id), None)
        if ann is None:
            return
        from .diagram_tabs import INNER_MODE, TAB_GIRDER_SIDE, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

        def pick(box, value):
            i = box.findData(value)
            if i >= 0:
                box.setCurrentIndex(i)
        v = ann.view
        if v in PIER_VIEWS:
            self.show_tab(TAB_PIER)
            pick(self.pier_no_box, min(max(1, ann.span_index), max(1, self._pier_model.pier_count)))
            pick(self.pier_face_box, next(k for k, view in PIER_FACES.items() if view == v))
        elif v == VIEW_SECTION:
            self.show_tab(TAB_SECTION)
            is_abut = is_section_abut_group(ann)
            self.show_abut_cb.setChecked(is_abut)
            if is_abut:
                pick(self.sec_abut_end_box, ann.output_group)
        else:
            pick(self.span_box, max(1, ann.span_index))
            if v in PLAN_VIEWS:
                self.show_tab(TAB_PLAN)
                if v == VIEW_PLAN_UPPER or self._plan_layer() == 'upper' or (
                        self._plan_part() and plan_part_of(ann, self._plan_parts) != self._plan_part()):
                    pick(self.plan_layer_box, 'upper' if v == VIEW_PLAN_UPPER else 'lower')
            else:
                side, gc = ('right' if v == VIEW_SIDE_RIGHT else 'left'), side_out_group(ann)
                codes = [g.code for g in sorted(self._plan_model.girders or [], key=lambda g: g.center_x)]
                outer = codes[-1 if side == 'right' else 0] if codes else ''
                if is_rail_inner(ann):
                    self.show_tab(TAB_SIDE)
                    if self.side_view_box.currentData() not in ('in_both', INNER_MODE[side]):
                        pick(self.side_view_box, INNER_MODE[side])
                elif self.girder_only_box.findData(gc) >= 0 and gc != outer:
                    self.show_tab(TAB_GIRDER_SIDE)
                    pick(self.girder_only_box, gc)
                    if self.girder_view_box.currentData() not in ('both', side):
                        pick(self.girder_view_box, side)
                else:
                    self.show_tab(TAB_SIDE)
                    pick(self.side_girder_box, '')
                    if self.side_view_box.currentData() not in ('both', side):
                        pick(self.side_view_box, side)
                self._active_side_pane = side
        self._on_overlay_selection_changed(ann.id)

    def _populate_rebar_target_menu(self):
        self._ann_import_menu.clear()
        self._add_bend_copy_actions(self._ann_import_menu)
        self._rebar_targets = extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0)
        u_act = self._ann_import_menu.addAction('只列 U≥2（剔除 U=1 缺失）')
        u_act.setCheckable(True)
        u_act.setChecked(self._u_filter)
        u_act.toggled.connect(self._set_u_filter)
        self._ann_import_menu.addSeparator()
        if not self._rebar_targets:
            act = self._ann_import_menu.addAction('（最新期沒有可帶入的缺失）')
            act.setEnabled(False)
            return
        for t in self._rebar_targets:
            self._ann_import_menu.addAction(
                f'{t["target_no"]} {t["label"]}',
                lambda _c=False, tgt=t: self.add_rebar_annotation(target=tgt),
            )

    def _set_u_filter(self, on: bool):
        self._u_filter = bool(on)
        self._rebar_targets = extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0)

    def _show_canvas_context_menu(self, global_pos, hit_ann_id: str):
        menu = QMenu(self)
        sel_ids = self._active_selected_ids()
        if hit_ann_id or sel_ids:
            if len(sel_ids) <= 1 and self._selected_ann_id:
                menu.addAction('✏ 編輯備註與引線說明…', lambda: self.open_note_dialog(self._selected_ann_id))
                menu.addAction('➕ 標註其他劣化位置（同群組）', lambda: self.add_grouped_annotation_from(self._selected_ann_id))
            menu.addAction('📋 複製標註 (Ctrl+D)', self.duplicate_selected_annotations)
            menu.addSeparator()
            menu.addAction('↔ 左右鏡像（沿橋中心線・保留原標註）', lambda: self.mirror_selected('vertical', keep_source=True))
            menu.addAction('↕ 上下鏡像（沿跨中線・保留原標註）', lambda: self.mirror_selected('horizontal', keep_source=True))
            menu.addAction('📐 CAD 兩點指定鏡像軸…', lambda: self.start_cad_mirror(keep_source=True))
            menu.addSeparator()
            if len(sel_ids) >= 2:
                menu.addAction('🔗 合併已選標註引線（保留編號）', lambda: self.merge_selected_leaders(unify_no=False))
                menu.addAction('🔗 合併已選標註引線（統一編號）', lambda: self.merge_selected_leaders(unify_no=True))
            menu.addAction('✨ 自動合併本圖相同劣化引線', lambda: self.auto_merge_current_view(unify_no=False))
            menu.addAction('✂ 解除引線合併', self.unmerge_selected_leaders)
            menu.addSeparator()
            menu.addAction('🗑 刪除已選標註 (Del)', self.delete_selected_annotation)
        else:
            self._add_bend_copy_actions(menu, global_pos)
            menu.addAction('＋ 在本圖新增標註', lambda: self.add_rebar_annotation(repair_type=self.ann_type_box.currentData()))
            menu.addAction('📐 繪製延伸線段…', self.start_extension_line_mode)
            menu.addAction('↔ 延伸橋台邊界線（左／右 1.5m）', lambda: self.add_boundary_extension_guides(1.5))
            if len(self._current_view_items()) >= 2:
                menu.addAction('✨ 自動合併本圖相同劣化引線', lambda: self.auto_merge_current_view(unify_no=False))
            if self._undo_stack:
                menu.addSeparator()
                menu.addAction('↶ 復原 (Ctrl+Z)', self.undo_annotations)
        menu.exec(global_pos)

    def set_photo_links(self, links: dict):
        """照片對應編號視窗的結果 {檔名: 'auto'｜'off'｜[No.x…]}：重設這些照片與各缺失的關聯。"""
        from .photo_link_dialog import without_photo
        photos = self._layout_photos()
        names = [str(p.get('filename') or '') for p in photos]
        anns = list(self._annotations)
        for p in photos:
            fn = str(p.get('filename') or '')
            if fn not in links:
                continue
            anns = without_photo(anns, p, names)
            if isinstance(links[fn], list):
                anns = [replace(a, photo_refs=[*(a.photo_refs or ()), fn]) if a.target_no.strip() in links[fn] else a for a in anns]
        if anns != self._annotations:
            self._push_undo()
            self._annotations = anns
            self._sync_overlays()
            self.annotations_changed.emit(list(self._annotations))

    def rename_photo_refs(self, names: dict[str, str]) -> int:
        """05.otherPic 照片更名 {舊檔名: 新檔名} 後，同步更新各缺失的照片關聯。回傳更新筆數。

        整批一次換完：01→02、02→03 這類連續改名逐張處理會把同一筆關聯連換兩次。
        """
        low = {str(k).strip().lower(): str(v).strip() for k, v in names.items() if str(v).strip()}
        changed = 0
        updated: list[DefectAnnotation] = []
        for a in self._annotations:
            refs = list(a.photo_refs or ())
            new_refs = list(dict.fromkeys(low.get(r.strip().lower(), r) for r in refs))
            if new_refs != refs:
                a = replace(a, photo_refs=new_refs)
                changed += 1
            updated.append(a)
        if changed:
            self._annotations = updated
            self._sync_overlays()
            self.annotations_changed.emit(list(self._annotations))
        return changed

    def open_note_dialog(self, ann_id: str):
        """連點兩下標註：開啟獨立備註視窗（可由劣化照片標題／最新期劣化帶入），完成後更新引線說明。"""
        ann = next((a for a in self._annotations if a.id == ann_id), None)
        if ann is None:
            return
        groups = [a.output_group for a in self._annotations if a.output_group]
        dlg = AnnotationNoteDialog(
            ann, siblings=self._annotations, ref_width_m=self._ref_width_for_view(ann.view),
            photos=self._layout_photos(),
            targets=extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0),
            groups=list(dict.fromkeys(groups)), plan_model=self._plan_model, parent=self,
            horiz=ann.view in PLAN_VIEWS and is_horizontal(self.plan_rot_box.currentData()),
        )
        if not dlg.exec():
            return
        new = dlg.result_annotation()
        sync_peers = dlg.sync_to_group()
        numbers: dict[str, str] = {}
        if sync_peers and new.target_no.strip() != ann.target_no.strip():
            # 同步勾選時編號也整組一起改；取消則維持原編號，其他修改照常套用
            peers = number_peers(self._annotations, ann)
            if len(peers) > 1:
                numbers = self._plan_number_change([a.id for a in peers], new.target_no.strip()) or {}
                if not numbers:
                    new = replace(new, target_no=ann.target_no)
        self._push_undo()
        self._apply_numbers(numbers)

        whole = dlg.whole_location()           # 整則引線的維修位置：同一則引線的每一筆都記，單筆的位置不動

        def own_loc(a) -> bool:
            return whole is not None or side_note_on_plan(a) or side_note_on_plan(new)

        removed_refs = set(ann.photo_refs or ()) - set(new.photo_refs or ())
        updated: list[DefectAnnotation] = []
        for a in self._annotations:
            if a.id == ann_id:
                updated.append(new)
            elif sync_peers and shares_callout(a, new):
                updated.append(replace(
                    a,
                    # 側視圖的側面標註各自標示位置，不能互相覆蓋
                    location_text=a.location_text if own_loc(a) else new.location_text,
                    location_auto=a.location_auto if own_loc(a) else new.location_auto,
                    deterioration=new.deterioration,
                    method=new.method,
                    note=new.note,
                    output_group=synced_output_group(a, new, self._plan_model),
                    leader_side=new.leader_side,
                    leader_dx=new.leader_dx,
                    leader_dy=new.leader_dy,
                    leader_h=dict(new.leader_h),
                    leader_tip=new.leader_tip,
                    leader_ok=new.leader_ok,
                    # 照片關聯只同步給同編號者（新增者加入、清除者移除）；引線群組內編號不同的缺失各自保留照片
                    photo_refs=([r for r in dict.fromkeys(list(a.photo_refs or ()) + list(new.photo_refs or ()))
                                 if r not in removed_refs]
                                if a.target_no.strip() == new.target_no.strip() else list(a.photo_refs or ())),
                ))
            else:
                updated.append(a)
        if whole is not None:
            updated = [replace(a, callout_loc=dict(whole)) if shares_callout(a, new) else a for a in updated]
        self._annotations = updated
        self._selected_ann_id = new.id
        self._selected_ann_ids = [new.id]
        self._plan_side_manual = ''
        self._annotations_edited()

    def add_rebar_annotation(self, *, target: dict | None = None, view: str | None = None,
                             repair_type: str | None = None) -> DefectAnnotation:
        """新增缺失標註（預設鋼筋外露；repair_type 或劣化帶入的種類可為混凝土裂縫／木本植生／金屬護欄／其他）。"""
        rtype = normalize_repair_type(repair_type or (target or {}).get('repair_type') or REPAIR_TYPE_REBAR)
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        v = view or self._current_view_kind()
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            self._leave_full_bridge('right' if v == VIEW_SIDE_RIGHT else 'left')
        # 單跨橋梁絕不建立於橋墩圖
        from .diagram_tabs import TAB_PIER
        if v in PIER_VIEWS and not self.diagram_tabs.isTabVisible(TAB_PIER):
            v = VIEW_SECTION
        ref_w = self._ref_width_for_view(v)
        default_wh = {
            '混凝土裂縫修補': (1.2, 0.15),
            '金屬護欄損傷': (1.2, 0.25),
            '木本植生清除': (0.6, 0.6),
            '橋面清理': (1.6, 1.0),
        }.get(rtype, {'m': (1.2, 0.25), '處': (0.6, 0.6)}.get(unit_of(rtype), (1.0, 0.6)))
        w = float(target['width']) if target else default_wh[0]
        h = float(target['height']) if target else default_wh[1]
        w = min(max(0.10, round(w, 2)), max(0.20, round(ref_w * 0.8, 2)))
        h = max(0.10, round(h, 2))

        if v in PLAN_VIEWS:
            span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
            x = round(max(0.0, (ref_w - w) / 2.0), 2)
            y = round(max(0.0, (span_l - h) / 2.0), 2)
            comp = detect_plan_component(self._plan_model, x, y, w, h, self._plan_part()) if v == VIEW_PLAN else detect_upper_component(self._plan_model, x, w)
            side = ''
        else:
            x = round(max(0.0, min(ref_w - w, 0.8)), 2)
            y = 0.40
            comp = target['code'] if target else ''
            if not comp and v == VIEW_SECTION and hasattr(self, 'bridge_canvas'):
                comp = self.bridge_canvas.detect_component(x, y, w, h)
            if not comp and v in PIER_VIEWS:
                y = self._new_pier_y(x, w, h)
                comp = self.pier_canvas.detect_component(x, y, w, h)
            if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
                x, y, h = self._new_side_box(v, w, h, keep_h=bool(target))
                comp = comp or self._side_canvas_and_zoom('right' if v == VIEW_SIDE_RIGHT else 'left')[0].detect_component(x, y, w, h)
            side = 'L' if (x + w / 2.0) <= ref_w / 2.0 else 'R'

        from ..core.annotations import DEFAULT_LOCATIONS
        side_gcode = ''
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            side_gcode = self._side_girder_code()
        loc_default = DEFAULT_LOCATIONS.get(rtype, '') if not target else ''
        # 指定主梁側視：維修位置自動寫成沿跨長範圍（例 1G1-3L~5L），不再預填「1G1左側」
        out_grp = side_gcode
        if not out_grp and v == VIEW_SECTION and hasattr(self, '_section_group'):
            out_grp = self._section_group() or ''        # 橫斷面 A1／A2 獨立圖面
        if not out_grp and v == VIEW_PLAN and self._plan_part() == PART_BOTTOM_SLAB:
            out_grp = PART_BOTTOM_SLAB                   # 箱涵底板：與頂板同編碼，以分組區分
            loc_default = loc_default or PART_BOTTOM_SLAB
        self._push_undo()
        ann = DefectAnnotation(
            id=next_annotation_id(self._annotations),
            view=v,
            span_index=self._view_index(v),
            x=x,
            y=y,
            width=w,
            height=h,
            side=side,
            target_no=(target['target_no'] if target else next_target_no(self._annotations)),
            der_id=(target['der_id'] if target else ''),
            component_code=comp or side_gcode or (target['code'] if target else ''),
            location_text=loc_default,
            output_group=out_grp,
            note='',
            repair_type=rtype,
            unit=unit_of(rtype),
            depth_m=float((target or {}).get('depth') or 0.0),
        )
        refresh_abut_group(ann, self._plan_model)
        self._annotations.append(ann)
        self._selected_ann_id = ann.id
        self._selected_ann_ids = [ann.id]
        self._plan_side_manual = ''
        self._refresh_annotations()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def _redetect(self, ann: DefectAnnotation):
        """橫斷面、橋墩、側視圖標註改變位置後（數值輸入、複製、鏡像）重新判讀構件；判讀不到時保留原編號。"""
        if ann.view in PLAN_VIEWS or ann.view != self._current_view_kind():
            return
        ov = self._active_overlay()
        code = ov.component_detector(ann.x, ann.y, ann.width, ann.height) if ov is not None and ov.component_detector else ''
        if code:
            ann.component_code = code
            refresh_abut_group(ann)

    def _new_pier_y(self, x: float, w: float, h: float) -> float:
        """橋墩立面圖新標註的高度：帽梁中央（沒有帽梁時為墩柱中段）。"""
        cap = next((s for s in self.pier_canvas.component_shapes() if s.kind == 'cap'), None)
        if cap is None:
            return 0.40
        _x, y0, _w, ch = cap.bbox()
        return round(max(0.0, y0 + ch - min(ch, h)), 2)

    def _side_view_center_x(self, side: str) -> float | None:
        """側視圖目前可見範圍中央的世界座標 x（放大捲動後新標註才會出現在眼前）。"""
        canvas, zoom = self._side_canvas_and_zoom(side)
        if not canvas.isVisible():
            return None
        canvas.repaint()                                  # 確保座標轉換為目前尺寸
        tf = canvas.overlay.transform()
        if tf is None:
            return None
        vp = zoom.viewport()
        pt = canvas.mapFrom(vp, vp.rect().center())
        return min(max(0.0, float(tf.to_world(pt.x(), pt.y())[0])), float(tf.max_x_m))

    def _leave_full_bridge(self, side: str):
        """側視圖選全橋時無法編輯單一標註：新增前自動切到畫面中央所在的橋跨。"""
        if self.span_box.currentData() != 0:
            return
        x = self._side_view_center_x(side) or 0.0
        spans = list(self._span_lengths_cache or [])
        order = range(len(spans), 0, -1) if side == 'right' else range(1, len(spans) + 1)      # 右側視圖自 A2 端起算
        want, acc = 1, 0.0
        for i in order:
            want, acc = i, acc + spans[i - 1]
            if x <= acc:
                break
        idx = self.span_box.findData(want)
        if idx >= 0:
            self.span_box.setCurrentIndex(idx)

    def delete_selected_annotation(self):
        sel_ids = self._active_selected_ids()
        if not sel_ids and self._selected_ann_id:
            sel_ids = [self._selected_ann_id]
        if not sel_ids:
            return
        self.delete_annotations(sel_ids)

    def delete_annotations(self, ids: list[str]):
        """刪除指定標註（不限目前圖面），可復原。"""
        drop = set(ids)
        if not any(a.id in drop for a in self._annotations):
            return
        self._push_undo()
        self._annotations = [a for a in self._annotations if a.id not in drop]
        self._selected_ann_ids = [i for i in self._selected_ann_ids if i not in drop]
        if self._selected_ann_id in drop:
            self._selected_ann_id = self._selected_ann_ids[0] if self._selected_ann_ids else ''
        self._annotations_edited()

    def _on_overlay_selection_changed(self, ann_id: str):
        self._selected_ann_id = ann_id or ''
        if self._selected_ann_id:
            if self._selected_ann_id not in self._selected_ann_ids:
                self._selected_ann_ids = [self._selected_ann_id]
        else:
            self._selected_ann_ids = []
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_inspector()
        self._sync_plan_side_preview()

    def _on_overlay_multi_selection_changed(self, ids: list):
        self._selected_ann_ids = list(ids or [])
        if self._selected_ann_ids and self._selected_ann_id not in self._selected_ann_ids:
            self._selected_ann_id = self._selected_ann_ids[0]
        elif not self._selected_ann_ids:
            self._selected_ann_id = ''
        self._sync_overlays()
        self._refresh_ann_inspector()
        self._sync_plan_side_preview()

    def _on_overlay_annotation_changed(self, ann_id: str):
        self._selected_ann_id = ann_id or self._selected_ann_id
        self._refresh_plan_dir_btn()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
