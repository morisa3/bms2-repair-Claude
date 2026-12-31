"""標註工具：延伸線、鏡像、合併引線、複製彎折與點選構件。"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import QMenu, QMessageBox

from ..core.annotation_merge import (
    auto_merge_same_defects, merge_annotations_leader, mirror_annotation, unmerge_annotations_leader,
)
from ..core.annotations import (
    callout_group_key, DefectAnnotation, detect_plan_component, detect_upper_component, ExtensionLine,
    next_annotation_id, next_extension_line_id, PIER_VIEWS, PLAN_VIEWS, RAIL_INNER, refresh_abut_group, VIEW_PLAN,
    VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
)


class AnnotationToolsMixin:
    """標註工具。"""

    # ── 延伸線段（外側參考線）─────────────────────────────────────

    def _current_view_extension_lines(self) -> list[ExtensionLine]:
        v = self._current_view_kind()
        if v in PIER_VIEWS:
            return self.pier_canvas.overlay.visible_extension_lines()
        si = self.current_span_index()
        if v in (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            grp = self._ext_line_group()
            return [ln for ln in self._extension_lines if ln.view == v and ln.span_index == si and ln.group == grp]
        return [ln for ln in self._extension_lines if ln.view == v]

    def _ext_line_group(self) -> str:
        """目前圖面的延伸線段歸屬；護欄內側視圖與橋跨側視圖分開。"""
        return RAIL_INNER if self._current_view_kind() in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT) and self._side_girder_code() == RAIL_INNER else ''

    def _populate_ext_line_menu(self):
        self._ann_ext_menu.clear()
        self._ann_ext_menu.addAction(
            '✏️ 兩點繪製延伸線段（可吸附橋角／Shift 鎖 45°）…',
            self.start_extension_line_mode,
        )
        self._ann_ext_menu.addAction(
            '↔ 一鍵延伸橋台邊界線（左／右各 1.5m）',
            lambda: self.add_boundary_extension_guides(1.5),
        )
        self._ann_ext_menu.addSeparator()
        cur_lines = self._current_view_extension_lines()
        clear_act = self._ann_ext_menu.addAction(
            f'🗑 清除本圖延伸線（{len(cur_lines)} 條）',
            self.clear_view_extension_lines,
        )
        clear_act.setEnabled(bool(cur_lines))

    def start_extension_line_mode(self):
        """進入 CAD 兩點繪製延伸線段模式（自動啟用缺失標註模式）。"""
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is not None:
            ov.start_line_mode()

    def _on_extension_line_added(self, x1: float, y1: float, x2: float, y2: float):
        self.add_extension_line(x1, y1, x2, y2)

    def add_extension_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        label: str = '',
        dashed: bool = True,
    ) -> ExtensionLine:
        self._push_undo()
        view = self._current_view_kind()
        si = self._view_index(view)
        ln = ExtensionLine(
            id=next_extension_line_id(self._extension_lines),
            view=view,
            span_index=si,
            x1=round(float(x1), 2),
            y1=round(float(y1), 2),
            x2=round(float(x2), 2),
            y2=round(float(y2), 2),
            label=label,
            dashed=dashed,
            group=self._ext_line_group(),
        )
        self._extension_lines.append(ln)
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return ln

    def add_boundary_extension_guides(self, length_m: float = 1.5) -> list[ExtensionLine]:
        """在目前圖面底邊（橋台線 y=0）左右兩側各延伸一條參考線（預設 1.5m），方便標註橋頭／翼牆外側缺失。"""
        self._push_undo()
        view = self._current_view_kind()
        si = self._view_index(view)
        ref_w = self._ref_width_for_view(view)
        ext = max(0.3, round(float(length_m), 2))
        added: list[ExtensionLine] = []
        for x1, y1, x2, y2 in ((-ext, 0.0, 0.0, 0.0), (ref_w, 0.0, round(ref_w + ext, 2), 0.0)):
            ln = ExtensionLine(
                id=next_extension_line_id(self._extension_lines),
                view=view,
                span_index=si,
                x1=x1, y1=y1, x2=x2, y2=y2,
                dashed=True,
                group=self._ext_line_group(),
            )
            self._extension_lines.append(ln)
            added.append(ln)
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return added

    def delete_extension_line(self, line_id: str) -> bool:
        if not any(ln.id == line_id for ln in self._extension_lines):
            return False
        self._push_undo()
        self._extension_lines = [ln for ln in self._extension_lines if ln.id != line_id]
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return True

    def clear_view_extension_lines(self) -> int:
        cur = {ln.id for ln in self._current_view_extension_lines()}
        if not cur:
            return 0
        self._push_undo()
        self._extension_lines = [ln for ln in self._extension_lines if ln.id not in cur]
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return len(cur)

    # ── CAD 鏡像操作 ─────────────────────────────────────────────

    def _populate_mirror_menu(self):
        self._ann_mirror_menu.clear()
        sel_ids = self._active_selected_ids()
        has_sel = bool(sel_ids)
        lbl_cnt = f'（已選 {len(sel_ids)} 筆）' if len(sel_ids) > 1 else ''
        actions = [
            (f'↔ 左右鏡像・沿橋中心線（保留原標註）{lbl_cnt}', lambda: self.mirror_selected('vertical', keep_source=True)),
            (f'↕ 上下鏡像・沿跨中線（保留原標註）{lbl_cnt}', lambda: self.mirror_selected('horizontal', keep_source=True)),
            (f'📐 CAD 兩點指定鏡像軸（保留原標註）…{lbl_cnt}', lambda: self.start_cad_mirror(keep_source=True)),
            None,
            (f'↔ 左右鏡像・不保留原標註（移動）{lbl_cnt}', lambda: self.mirror_selected('vertical', keep_source=False)),
            (f'↕ 上下鏡像・不保留原標註（移動）{lbl_cnt}', lambda: self.mirror_selected('horizontal', keep_source=False)),
            (f'📐 CAD 兩點指定鏡像軸（移動）…{lbl_cnt}', lambda: self.start_cad_mirror(keep_source=False)),
        ]
        for item in actions:
            if item is None:
                self._ann_mirror_menu.addSeparator()
                continue
            txt, fn = item
            act = self._ann_mirror_menu.addAction(txt, fn)
            act.setEnabled(has_sel)
        if not has_sel:
            self._ann_mirror_menu.addSeparator()
            hint = self._ann_mirror_menu.addAction('（請先點選要鏡像的標註；Ctrl＋點選可多選）')
            hint.setEnabled(False)

    def start_cad_mirror(self, *, keep_source: bool = True):
        """進入 CAD 兩點指定鏡像軸互動模式。"""
        if not self._active_selected_ids():
            return
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is not None:
            ov.start_mirror_mode(keep_source=keep_source)

    def mirror_selected(
        self,
        axis: str = 'vertical',
        *,
        axis_pos: float | None = None,
        keep_source: bool = True,
    ) -> list[DefectAnnotation]:
        """對目前選取的標註執行鏡像（axis='vertical' 左右鏡像，'horizontal' 上下鏡像）。"""
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return []
        targets = [a for a in self._annotations if a.id in sel_ids]
        if not targets:
            return []
        v = targets[0].view
        ref_w = self._ref_width_for_view(v)
        ref_h = self._ref_height_for_view(v)
        pos = (ref_w / 2.0 if axis == 'vertical' else ref_h / 2.0) if axis_pos is None else float(axis_pos)

        self._push_undo()
        created: list[DefectAnnotation] = []
        plan_of = self.plan_for if v == VIEW_PLAN else lambda _a: None
        # 全橋平面圖指定水平鏡像軸：換算成以各標註所屬橋跨起算
        pos_of = (lambda a: pos - self.plan_canvas.overlay.span_offset(a)) if axis != 'vertical' and axis_pos is not None and v in PLAN_VIEWS else lambda _a: pos
        if keep_source:
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos_of(a), ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=next_annotation_id(self._annotations),
                    plan_model=plan_of(a),
                )
                self.plan_canvas.overlay.rehome(m_ann)
                self._redetect(m_ann)
                self._annotations.append(m_ann)
                created.append(m_ann)
            self._selected_ann_ids = [a.id for a in created]
            self._selected_ann_id = created[-1].id
        else:
            repl: dict[str, DefectAnnotation] = {}
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos_of(a), ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=a.id, plan_model=plan_of(a),
                )
                self.plan_canvas.overlay.rehome(m_ann)
                self._redetect(m_ann)
                repl[a.id] = m_ann
                created.append(m_ann)
            self._annotations = [repl.get(a.id, a) for a in self._annotations]
        self._plan_side_manual = ''
        self._refresh_annotations()
        self._refresh_wrap_strips()
        self.annotations_changed.emit(list(self._annotations))
        return created

    # ── 相同劣化引線合併 ──────────────────────────────────────────

    def _populate_merge_menu(self):
        self._ann_merge_menu.clear()
        vis = self._current_view_items()
        sel_ids = self._active_selected_ids()

        a_auto_keep = self._ann_merge_menu.addAction(
            '✨ 自動合併本圖相同劣化引線（保留原編號，例 No.1、No.2）',
            lambda: self.auto_merge_current_view(unify_no=False),
        )
        a_auto_uni = self._ann_merge_menu.addAction(
            '✨ 自動合併本圖相同劣化引線（統一為同一編號）',
            lambda: self.auto_merge_current_view(unify_no=True),
        )
        a_auto_keep.setEnabled(len(vis) >= 2)
        a_auto_uni.setEnabled(len(vis) >= 2)

        self._ann_merge_menu.addSeparator()
        a_sel_keep = self._ann_merge_menu.addAction(
            f'🔗 合併已選標註引線（保留原編號）' + (f'（{len(sel_ids)} 筆）' if len(sel_ids) >= 2 else ''),
            lambda: self.merge_selected_leaders(unify_no=False),
        )
        a_sel_uni = self._ann_merge_menu.addAction(
            f'🔗 合併已選標註引線（統一為首筆編號）' + (f'（{len(sel_ids)} 筆）' if len(sel_ids) >= 2 else ''),
            lambda: self.merge_selected_leaders(unify_no=True),
        )
        a_sel_keep.setEnabled(len(sel_ids) >= 2)
        a_sel_uni.setEnabled(len(sel_ids) >= 2)

        # 單選時可直接選擇併入本圖的另一個引線群組（不需按 Ctrl 多選也能合併！）
        if len(sel_ids) == 1:
            cur = self._selected_annotation()
            if cur is not None:
                cur_key = callout_group_key(cur)
                other_groups: dict[str, list[DefectAnnotation]] = {}
                for a in vis:
                    k = callout_group_key(a)
                    if k != cur_key:
                        other_groups.setdefault(k, []).append(a)
                if other_groups:
                    sub = self._ann_merge_menu.addMenu('🔗 將目前標註併入…')
                    for k, grp in other_groups.items():
                        nos = '、'.join(dict.fromkeys(x.target_no or x.id for x in grp))
                        det, _ = grp[0].texts()
                        sub.addAction(
                            f'{nos}（{det or grp[0].repair_type}）— 保留各自編號',
                            lambda _c=False, tk=k: self.merge_into_group(tk, unify_no=False),
                        )
                        sub.addAction(
                            f'{nos}（{det or grp[0].repair_type}）— 統一為 {grp[0].target_no or nos}',
                            lambda _c=False, tk=k: self.merge_into_group(tk, unify_no=True),
                        )

        self._ann_merge_menu.addSeparator()
        can_unmerge = False
        if sel_ids:
            for sid in sel_ids:
                a = next((x for x in vis if x.id == sid), None)
                if a is not None:
                    k = callout_group_key(a)
                    if a.leader_group or sum(1 for x in vis if callout_group_key(x) == k) >= 2:
                        can_unmerge = True
                        break
        a_unmerge = self._ann_merge_menu.addAction('✂ 解除引線合併（獨立為單獨引線）', self.unmerge_selected_leaders)
        a_unmerge.setEnabled(can_unmerge)

    def auto_merge_current_view(self, *, unify_no: bool = False) -> tuple[int, int]:
        """自動合併目前圖面內「相同劣化（同種類＋同劣化類型＋同工法＋同分組）」的引線。"""
        v = self._current_view_kind()
        si = self._view_index(v)
        snap = self._snapshot_annotations()
        groups_cnt, affected = auto_merge_same_defects(self._annotations, view=v, span_index=si, unify_no=unify_no)
        if groups_cnt == 0:
            return 0, 0
        self._undo_stack.append(snap)
        self._redo_stack.clear()
        self._refresh_undo_buttons()
        self._annotations_edited()
        return groups_cnt, affected

    def merge_selected_leaders(self, *, unify_no: bool = False) -> int:
        sel_ids = self._active_selected_ids()
        if len(sel_ids) < 2:
            return 0
        self._push_undo()
        cnt = merge_annotations_leader(self._annotations, sel_ids, unify_no=unify_no)
        self._annotations_edited()
        return cnt

    def merge_into_group(self, target_group_key: str, *, unify_no: bool = False) -> int:
        cur = self._selected_annotation()
        if cur is None:
            return 0
        vis = self._current_view_items()
        peers = [a for a in vis if callout_group_key(a) == target_group_key]
        if not peers:
            return 0
        self._push_undo()
        cnt = merge_annotations_leader(self._annotations, [peers[0].id] + [p.id for p in peers[1:]] + [cur.id], unify_no=unify_no)
        self._annotations_edited()
        return cnt

    def unmerge_selected_leaders(self) -> int:
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return 0
        snap = self._snapshot_annotations()
        cnt = unmerge_annotations_leader(self._annotations, sel_ids)
        if cnt == 0:
            return 0
        self._undo_stack.append(snap)
        self._redo_stack.clear()
        self._refresh_undo_buttons()
        self._annotations_edited()
        return cnt

    # ── 複製與右鍵選單 ────────────────────────────────────────────

    def duplicate_selected_annotations(self) -> list[DefectAnnotation]:
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return []
        targets = [a for a in self._annotations if a.id in sel_ids]
        if not targets:
            return []
        self._push_undo()
        created: list[DefectAnnotation] = []
        v = targets[0].view
        ref_w = self._ref_width_for_view(v)
        ref_h = self._ref_height_for_view(v)
        for a in targets:
            nx = round(min(ref_w + 5.0 - a.width, a.x + 0.30), 2)
            ny = round(min(ref_h + 5.0 - a.height, a.y + 0.30), 2)
            dup = replace(
                a,
                id=next_annotation_id(self._annotations),
                x=nx,
                y=ny,
            )
            if dup.view == VIEW_PLAN:
                self.plan_canvas.overlay.rehome(dup)
                code = detect_plan_component(self.plan_for(dup), dup.x, dup.y, dup.width, dup.height, self._plan_part())
                if code:
                    dup.component_code = code
                refresh_abut_group(dup, self.plan_for(dup))
            else:
                dup.update_auto_side(ref_w)
                self._redetect(dup)
            self._annotations.append(dup)
            created.append(dup)
        self._selected_ann_ids = [a.id for a in created]
        self._selected_ann_id = created[-1].id
        self._refresh_annotations()
        self._refresh_wrap_strips()
        self.annotations_changed.emit(list(self._annotations))
        return created

    def _side_bends(self, view: str) -> list[DefectAnnotation]:
        """目前側視圖上看得到的平面圖側面彎折（來源為平面圖標註）。"""
        side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
        by_id = {a.id: a for a in self._annotations}
        return [by_id[s[5]] for s in self._wrap_strips_for(side, self._side_girder_code()) if s[5] in by_id]

    def _new_side_box(self, view: str, w: float, h: float, *, keep_h: bool) -> tuple[float, float, float]:
        """側視圖新標註的 (x, y, 高)：置於可見範圍中央、主梁底起算；高度沿用同主梁平面圖標註的側面彎折。"""
        ref_w = self._ref_width_for_view(view)
        cx = self._side_view_center_x('right' if view == VIEW_SIDE_RIGHT else 'left')
        x = round(min(max(0.0, (ref_w / 2.0 if cx is None else round(cx, 1)) - w / 2.0), max(0.0, ref_w - w)), 2)
        bends = self._side_bends(view)
        if bends and not keep_h:
            h = bends[-1].wrap_right_m if view == VIEW_SIDE_RIGHT else bends[-1].wrap_left_m
        # 避開已有的彎折側面與標註，往右找空位；沒有空位時維持原位
        side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
        used = [(s[1], s[1] + s[3]) for s in self._wrap_strips_for(side, self._side_girder_code())]
        used += [(a.x, a.x + a.width) for a in self._side_canvas_and_zoom(side)[0].overlay.visible_items() if a.y < h]
        free = x
        for u0, u1 in sorted(used):
            if free < u1 + 0.2 and free + w > u0 - 0.2:
                free = round(u1 + 0.3, 2)
        if free + w <= ref_w:
            x = free
        return x, 0.0, max(0.05, round(h, 2))

    def copy_bend_to_side(self, src_ann_id: str, view: str | None = None) -> DefectAnnotation | None:
        """複製平面圖標註的側面彎折（編號、長度、高度）為側視圖獨立標註，供只有側面的缺失移到正確位置。

        與來源不連動；同編號者的位置與數量併入平面圖引線說明。
        """
        src = next((a for a in self._annotations if a.id == src_ann_id), None)
        v = view or self._current_view_kind()
        if src is None or v not in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return None
        right = v == VIEW_SIDE_RIGHT
        strip = next((s for s in self._span_wrap_strips('right' if right else 'left', self._side_girder_code(), src.span_index,
                                                        self._ref_width_for_view(v)) if s[5] == src.id), None)
        if strip is None:
            return None
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        self._leave_full_bridge('right' if right else 'left')
        _tag, sx, sz, sw, sh = strip[:5]
        ref_w = self._ref_width_for_view(v)
        # 放在來源旁邊的空位；靠近跨端放不下時改放另一側
        x = sx + sw + 0.5 if sx + 2 * sw + 0.5 <= ref_w else max(0.0, sx - sw - 0.5)
        self._push_undo()
        ann = replace(
            src, id=next_annotation_id(self._annotations), view=v, x=round(x, 2), y=round(sz, 2), width=round(sw, 2), height=round(sh, 2),
            side='', wrap_left_m=0.0, wrap_right_m=0.0, location_text='', output_group=self._side_girder_code(), note='',
            area_override_m2=0.0, area_formula='', shape_box=[], shape_poly=[], photo_refs=[],      # 關聯留在來源；之後改編號才不會一張照片對到兩個編號
        )
        ann.update_auto_side(ref_w)
        self._annotations.append(ann)
        self._selected_ann_id, self._selected_ann_ids = ann.id, [ann.id]
        self._refresh_annotations()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def _add_bend_copy_actions(self, menu: QMenu, global_pos=None) -> bool:
        """側視圖選單：列出可複製的側面彎折；游標正在某一段上時只列該段。"""
        v = self._current_view_kind()
        if v not in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return False
        side = 'right' if v == VIEW_SIDE_RIGHT else 'left'
        strips = self._wrap_strips_for(side, self._side_girder_code())
        if global_pos is not None:
            canvas = self._side_canvas_and_zoom(side)[0]
            tf = canvas.overlay.transform()
            pt = canvas.mapFromGlobal(global_pos)
            hit = [s for s in strips if tf is not None and tf.rect_to_px(*s[1:5]).adjusted(-3, -3, 3, 3).contains(pt.x(), pt.y())]
            strips = hit or strips
        for s in strips:
            menu.addAction(f'📋 複製側面彎折 {s[6]}（高 {s[4] * 100:.0f}cm）→ 獨立側面標註', lambda _c=False, i=s[5]: self.copy_bend_to_side(i, v))
        if strips:
            menu.addSeparator()
        return bool(strips)

    def add_grouped_annotation_from(self, src_ann_id: str) -> DefectAnnotation | None:
        """右鍵「標註其他劣化位置」：新增一筆同群組標註（共用引線、編號與備註文字），方便標註多處相同缺失。"""
        src = next((a for a in self._annotations if a.id == src_ann_id), None)
        if src is None:
            return None
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        v = src.view
        ref_w = self._ref_width_for_view(v)
        w = max(0.10, round(float(src.width or 1.0), 2))
        h = max(0.10, round(float(src.height or 0.6), 2))
        if v in PLAN_VIEWS:
            span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
            x = round(min(max(0.0, src.x + 0.6), max(0.0, ref_w - w)), 2)
            y = round(min(max(0.0, src.y + 0.6), max(0.0, span_l - h)), 2)
            if abs(x - src.x) < 0.05 and abs(y - src.y) < 0.05:
                x = round(max(0.0, (ref_w - w) / 2.0), 2)
                y = round(max(0.0, (span_l - h) / 2.0), 2)
            comp = detect_plan_component(self.plan_for(src), x, y, w, h, self._plan_part()) if v == VIEW_PLAN else detect_upper_component(self.plan_for(src), x, w)
            side = ''
        else:
            x = round(min(max(0.0, src.x + 0.6), max(0.0, ref_w - w)), 2)
            y = round(max(0.0, src.y), 2)
            comp = src.component_code
            side = 'L' if (x + w / 2.0) <= ref_w / 2.0 else 'R'
        self._push_undo()
        ann = DefectAnnotation(
            id=next_annotation_id(self._annotations),
            view=v,
            span_index=src.span_index,
            x=x,
            y=y,
            width=w,
            height=h,
            side=side,
            target_no=src.target_no,
            der_id=src.der_id,
            component_code=comp or src.component_code,
            repair_type=src.repair_type,
            unit=src.unit,
            note=src.note,
            location_text=src.custom_location_raw,
            deterioration=src.deterioration,
            method=src.method,
            output_group=src.output_group,
            dim_h_pos=src.dim_h_pos,
            dim_v_pos=src.dim_v_pos,
            leader_group=src.leader_group,
            leader_side=src.leader_side,
            leader_dx=src.leader_dx,
            leader_dy=src.leader_dy,
            leader_h=dict(src.leader_h),
            leader_tip=src.leader_tip,
            depth_m=src.depth_m,
        )
        self._annotations.append(ann)
        self._selected_ann_id = ann.id
        self._selected_ann_ids = [ann.id]
        self._plan_side_manual = ''
        self._refresh_annotations()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    # ── 點選構件：自動帶入構件範圍與面積 ────────────────────────────

    def _component_shapes_for(self, view: str, span: int = 0):
        from ..core.component_pick import plan_component_shapes, side_component_shapes
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
            canvas = self._side_canvas_and_zoom(side)[0]
            if canvas.is_inner():
                return canvas.inner_shapes()
            g_h = self._effective_girder_height()
            return side_component_shapes(
                self._plan_model, side, girder_code=self._side_girder_code() or canvas.outer_girder_code(), girder_h=g_h,
                deck_t=float(self._model.deck_thickness or 0.25), rail_h=float(self._model.railing_height or 0.85) if canvas.show_railing() else 0.0) + canvas.support_shapes(self._side_girder_code())
        if view == VIEW_SECTION:
            return self.bridge_canvas.component_shapes()
        if view in PIER_VIEWS:
            return self.pier_canvas.component_shapes()
        if view == VIEW_PLAN:
            return plan_component_shapes(self.span_plan(span) if span else self._plan_model, self._effective_girder_height())
        return []

    def start_component_pick(self):
        v = self._current_view_kind()
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            self._leave_full_bridge(self._active_side())
        elif v == VIEW_PLAN_UPPER:
            QMessageBox.information(self, '點選構件', '上構平面圖（路面＋護欄）不支援點選構件，請切換到下構平面圖、立面圖或側視圖。')
            return
        if not self._component_shapes_for(v):
            QMessageBox.information(self, '點選構件', '此圖面目前沒有可點選的構件（請確認主梁／橫隔梁資料）。')
            return
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is None:
            return
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            # 左右並覽時兩側都可點選，點到哪一側就建立在哪一側
            for c in self._side_canvases():
                if c.isVisible():
                    c.overlay.start_pick_mode()
            return
        ov.start_pick_mode()

    def _on_component_picked(self, x: float, y: float):
        self._cancel_side_pick()
        v = self._current_view_kind()
        from ..core.component_pick import apply_shape, shape_at
        reach = None
        if v == VIEW_PLAN:                     # 平面圖：點在構件外 8px 內也算（窄懸臂端可點橋面板外緣）
            ov = self._active_overlay()
            tf = ov.transform() if ov is not None else None
            if tf is not None:
                reach = (8.0 / max(tf.sx, 1e-6), 8.0 / max(tf.sy, 1e-6))
        span = 0                               # 全橋平面圖：點到哪一跨就標在哪一跨
        if v == VIEW_PLAN and self.span_box.currentData() == 0:
            spans, span = self._span_lengths_cache, 1
            while span < len(spans) and y >= spans[span - 1]:
                y -= spans[span - 1]
                span += 1
        shp = shape_at(self._component_shapes_for(v, span), x, y, reach)
        if shp is None:
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QToolTip
            QToolTip.showText(QCursor.pos(), '此位置沒有可點選的構件（請點在主梁、橫隔梁、橋面板、護欄、橋台、橋墩或防落上；Esc／右鍵取消）')
            self.start_component_pick()        # 點空時保留點選模式，不必重按按鈕
            return
        ann = self.add_rebar_annotation(view=v, repair_type=self.ann_type_box.currentData())
        if span:
            ann.span_index = span
        apply_shape(ann, shp)
        refresh_abut_group(ann, self.plan_for(ann))
        if v == VIEW_SECTION or v in PIER_VIEWS:
            ann.update_auto_side(self._ref_width_for_view(v))
        self._annotations_edited()
        return ann
