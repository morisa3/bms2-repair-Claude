"""缺失標註的滑鼠與鍵盤操作：點選、拖曳、鏡像、延伸線與吸附。"""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt

from ..core.annotations import DefectAnnotation, ExtensionLine, snap_val, VIEW_PLAN
from ..core.leader_layout import AUTO_SIDE, lead_of, leader_pos, LIMIT_H, LIMIT_V, mark_leader_done, set_line_value
from .overlay_paint import _HANDLE_R, WorldTransform

_HIT_PAD = 6.0
_HANDLE_CURSORS: dict[str, Qt.CursorShape] = {
    'tl': Qt.CursorShape.SizeFDiagCursor,
    'br': Qt.CursorShape.SizeFDiagCursor,
    'tr': Qt.CursorShape.SizeBDiagCursor,
    'bl': Qt.CursorShape.SizeBDiagCursor,
    't': Qt.CursorShape.SizeVerCursor,
    'b': Qt.CursorShape.SizeVerCursor,
    'l': Qt.CursorShape.SizeHorCursor,
    'r': Qt.CursorShape.SizeHorCursor,
}


class OverlayMouseMixin:
    """標註操作。"""

    # ------------------------------------------------------------ 滑鼠與鍵盤互動

    def _hit_test(self, pos: QPointF) -> tuple[DefectAnnotation | None, str]:
        tf = self._transform
        if tf is None:
            return None, ''
        vis = self.visible_items()
        # 優先檢查目前已選取框的 8 向控制點
        for ann in vis:
            if ann.id == self._selected_id:
                r = tf.rect_to_px(ann.x, self._ann_display_y(ann), ann.width, ann.height)
                for hname, hpt in self._handle_points(r).items():
                    if (pos - hpt).manhattanLength() <= _HANDLE_R + _HIT_PAD:
                        return ann, hname
        # 反向檢查框本體（後繪製者優先）
        for ann in reversed(vis):
            r = tf.rect_to_px(ann.x, self._ann_display_y(ann), ann.width, ann.height).adjusted(-3, -3, 3, 3)
            if r.contains(pos):
                return ann, 'move'
        return None, ''

    def _hit_extension_line(self, pos: QPointF) -> ExtensionLine | None:
        tf = self._transform
        if tf is None:
            return None
        px, py = pos.x(), pos.y()
        for ln in reversed(self.visible_extension_lines()):
            a = tf.to_px(ln.x1, ln.y1)
            b = tf.to_px(ln.x2, ln.y2)
            vx, vy = b.x() - a.x(), b.y() - a.y()
            seg_len2 = vx * vx + vy * vy
            if seg_len2 < 1e-6:
                d = math.hypot(px - a.x(), py - a.y())
            else:
                t = max(0.0, min(1.0, ((px - a.x()) * vx + (py - a.y()) * vy) / seg_len2))
                d = math.hypot(px - (a.x() + t * vx), py - (a.y() + t * vy))
            if d <= 6.5:
                return ln
        return None

    def _line_mode_event(self, event, et) -> bool:
        """延伸線段兩點繪製模式：Esc／右鍵取消、左鍵點兩點、移動時即時預覽（吸附與 Shift 鎖角）。"""
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_line_mode()
            return True
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_line_mode()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                mods = event.modifiers()
                shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                alt = bool(mods & Qt.KeyboardModifier.AltModifier)
                if self._line_p1_world is None:
                    wpt = self._snap_line_point(pos, alt=alt)
                    self._line_p1_world = wpt
                    self._line_hover_world = wpt
                    self._canvas.update()
                else:
                    p1 = self._line_p1_world
                    p2 = self._snap_line_point(pos, ortho_from=p1, shift=shift, alt=alt)
                    self.cancel_line_mode(emit=False)
                    if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) >= 0.05:
                        self.extension_line_added.emit(p1[0], p1[1], p2[0], p2[1])
                return True
        if et == QEvent.Type.MouseMove:
            pos = event.position()
            mods = event.modifiers()
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            self._line_hover_world = self._snap_line_point(
                pos, ortho_from=self._line_p1_world, shift=shift, alt=alt,
            )
            self._canvas.update()
            return True
        return False

    def _mirror_mode_event(self, event, et) -> bool:
        """兩點鏡像模式：Esc／右鍵取消、左鍵點兩點定鏡像軸、移動時即時預覽。"""
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_mirror_mode()
            return True
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_mirror_mode()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                wpt = self._transform.to_world(pos.x(), pos.y())
                if self._mirror_p1_world is None:
                    self._mirror_p1_world = wpt
                    self._mirror_hover_world = wpt
                    self._canvas.update()
                else:
                    self._mirror_hover_world = wpt
                    axis_info = self._mirror_axis_preview()
                    keep = self._mirror_keep_source
                    self.cancel_mirror_mode(emit=False)
                    if axis_info is not None:
                        self.mirror_committed.emit(axis_info[0], axis_info[1], keep)
                return True
        if et == QEvent.Type.MouseMove:
            pos = event.position()
            self._mirror_hover_world = self._transform.to_world(pos.x(), pos.y())
            self._canvas.update()
            return True
        return False

    def _on_right_press(self, event) -> bool:
        """右鍵：未選取的缺失先改為單選，再發出右鍵選單請求。"""
        pos = event.position()
        ann, _mode = self._hit_test(pos)
        if ann is not None and ann.id not in self._selected_ids:
            self._selected_id = ann.id
            self._selected_ids = [ann.id]
            self._selected_line_id = ''
            self.selection_changed.emit(ann.id)
            self.multi_selection_changed.emit(list(self._selected_ids))
            self._canvas.update()
        gpos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else QPoint()
        self.context_menu_requested.emit(gpos, ann.id if ann is not None else '')
        return True

    def _on_left_press(self, event) -> bool:
        """左鍵按下：選取／多選（Ctrl、Shift）、開始拖曳缺失或控制點、選取延伸線段、拖曳引線說明框，或點空白處取消選取。"""
        pos = event.position()
        ann, mode = self._hit_test(pos)
        multi_mod = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        if ann is not None:
            self._selected_line_id = ''
            self._canvas.setFocus(Qt.FocusReason.MouseFocusReason)
            if multi_mod and mode == 'move':
                if ann.id in self._selected_ids:
                    if len(self._selected_ids) > 1:
                        self._selected_ids.remove(ann.id)
                        self._selected_id = self._selected_ids[0]
                else:
                    self._selected_ids.append(ann.id)
                    self._selected_id = ann.id
                self.selection_changed.emit(self._selected_id)
                self.multi_selection_changed.emit(list(self._selected_ids))
                self._canvas.update()
                return True
            if ann.id not in self._selected_ids or mode != 'move':
                self._selected_id = ann.id
                self._selected_ids = [ann.id]
                self.selection_changed.emit(ann.id)
                self.multi_selection_changed.emit(list(self._selected_ids))
            elif self._selected_id != ann.id:
                self._selected_id = ann.id
                self.selection_changed.emit(ann.id)
            self._drag_ann = ann
            self._drag_mode = mode
            self._drag_moved = False
            self._drag_start_world = self._transform.to_world(pos.x(), pos.y())
            self._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
            self._drag_multi_orig = {
                a.id: (a.x, a.y) for a in self.visible_items() if a.id in self._selected_ids
            }
            self._canvas.update()
            return True
        hit_line = self._hit_extension_line(pos)
        if hit_line is not None:
            self._canvas.setFocus(Qt.FocusReason.MouseFocusReason)
            if self._selected_id or self._selected_ids:
                self._selected_id = ''
                self._selected_ids = []
                self.selection_changed.emit('')
                self.multi_selection_changed.emit([])
            self._selected_line_id = hit_line.id
            self._canvas.update()
            return True
        # 直接左鍵拖曳引線說明文字框以調整引線位置（leader_dx / leader_dy；若舊值超界則由目前實際位置起算）
        for crect, cgroup in self._callout_rects:
            if crect.contains(pos):
                self._drag_callout = cgroup
                self._drag_callout_start_px = pos
                self._drag_side, orig_dx, orig_dy = leader_pos(lead_of(cgroup, self._horiz), self._horiz)
                if not self._horiz and abs(float(cgroup[0].leader_dy or 0.0)) > 12.0 and self._transform is not None:
                    tf_c = self._transform
                    px_y = tf_c.sx if tf_c.rotation_deg in (90, 270) else tf_c.sy
                    top_ref = min(tf_c.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height).top() for a in cgroup)
                    orig_dy = snap_val((top_ref - crect.top()) / max(px_y, 1e-6), 0.1)
                if self._horiz and self._drag_side in (AUTO_SIDE, 'top'):
                    self._drag_side, orig_dx, orig_dy = self._stacked_offset(cgroup)
                self._drag_callout_orig_dxy = (orig_dx, orig_dy)
                self._drag_moved = False
                self._canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
        seg = self._hit_leader(pos)
        if seg is not None:
            self._drag_leader, self._drag_callout_start_px, self._drag_moved = seg, pos, False
            return True
        changed_sel = bool(self._selected_id or self._selected_ids or self._selected_line_id)
        if changed_sel:
            self._selected_id = ''
            self._selected_ids = []
            self._selected_line_id = ''
            self.selection_changed.emit('')
            self.multi_selection_changed.emit([])
            self._canvas.update()
        return False

    def _on_mouse_move(self, event) -> bool:
        """滑鼠移動：拖曳引線說明框、拖曳缺失／控制點，否則依位置更新游標形狀。"""
        pos = event.position()
        if self._drag_callout is not None and self._transform is not None:
            if not self._drag_moved:
                # 手抖小於 4px 仍視為點選（含連點兩下開備註），不開始拖曳
                if (pos - self._drag_callout_start_px).manhattanLength() < 4:
                    return True
                self._drag_moved = True
                self.drag_started.emit()
                self._freeze_auto_callouts()
            step = 0.01 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.1
            dpx = pos.x() - self._drag_callout_start_px.x()
            dpy = pos.y() - self._drag_callout_start_px.y()
            px_per_x = self._transform.sy if self._transform.rotation_deg in (90, 270) else self._transform.sx
            px_per_y = self._transform.sx if self._transform.rotation_deg in (90, 270) else self._transform.sy
            lx, ly = LIMIT_H if self._horiz else LIMIT_V
            ndx = max(-lx, min(lx, snap_val(self._drag_callout_orig_dxy[0] + dpx / max(px_per_x, 1e-6), step)))
            ndy = max(-ly, min(ly, snap_val(self._drag_callout_orig_dxy[1] - dpy / max(px_per_y, 1e-6), step)))
            self._set_group_leader(self._drag_callout, self._drag_side, ndx, ndy)
            self._canvas.update()
            return True
        if self._drag_leader is not None and self._transform is not None:
            if not self._drag_moved:
                if (pos - self._drag_callout_start_px).manhattanLength() < 4:
                    return True
                self._drag_moved = True
                self.drag_started.emit()
                self._freeze_auto_callouts()
                for a in self._leader_group(self._drag_leader[5]):
                    mark_leader_done(a, self._horiz, True)
            self._apply_leader_drag(pos)
            self._canvas.update()
            return True
        if self._drag_ann is not None and self._drag_mode:
            if not self._drag_moved:
                self._drag_moved = True
                self.drag_started.emit()
            step = 0.01 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.05
            self._apply_drag(pos, step)
            return True
        _, mode = self._hit_test(pos)
        if mode == 'move':
            self._canvas.setCursor(Qt.CursorShape.SizeAllCursor)
        elif mode in _HANDLE_CURSORS:
            self._canvas.setCursor(_HANDLE_CURSORS[mode])
        elif any(crect.contains(pos) for crect, _g in self._callout_rects):
            self._canvas.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._hit_extension_line(pos) is not None:
            self._canvas.setCursor(Qt.CursorShape.PointingHandCursor)
        elif (seg := self._hit_leader(pos)) is not None:
            self._canvas.setCursor(Qt.CursorShape.SizeVerCursor if self._leader_moves_vertically(seg) else Qt.CursorShape.SizeHorCursor)
        else:
            self._canvas.unsetCursor()
        return False

    def _on_left_release(self, event) -> bool:
        """左鍵放開：結束引線說明框或缺失拖曳並通知變更。"""
        if self._drag_callout is not None:
            group = self._drag_callout
            cid = group[0].id
            was_moved = self._drag_moved
            self._drag_callout = None
            self._drag_moved = False
            self._canvas.unsetCursor()
            if was_moved:
                self._flip_callout_side_if_crossed(group)
                self.annotation_changed.emit(cid)
            self._canvas.update()
            return True
        if self._drag_leader is not None:
            cid, was_moved = self._drag_leader[5][0].id, self._drag_moved
            self._drag_leader, self._drag_moved = None, False
            self._canvas.unsetCursor()
            if was_moved:
                self.annotation_changed.emit(cid)
            self._canvas.update()
            return True
        if self._drag_ann is not None:
            changed_id = self._drag_ann.id
            was_moved = self._drag_moved
            self._drag_ann = None
            self._drag_mode = ''
            self._active_snap_guides = (None, None)
            moved_ids = set(self._drag_multi_orig) | {changed_id}
            self._drag_multi_orig.clear()
            self._drag_moved = False
            if was_moved:
                for a in [a for a in self._items if a.id in moved_ids]:
                    self.rehome(a)
                self.annotation_changed.emit(changed_id)
            self._canvas.update()
            return True
        return False

    def _leader_group(self, group: list[DefectAnnotation]) -> list[DefectAnnotation]:
        """畫面上的群組成員加上側視圖投影者的原標註（調整引線時一起寫入）。"""
        return group + [s for s in self._callout_sources(group) if s not in group]

    def _hit_leader(self, pos: QPointF) -> tuple | None:
        """游標 5px 內最近的引線線段（No.x 旁的短線不可拖）。"""
        best, best_d = None, 5.0
        for seg in self._leader_segs:
            kind, x1, y1, x2, y2, _g, a, _geo = seg
            if kind == 'stub' or (kind == 'branch' and a.from_side):
                continue
            dx = max(min(x1, x2) - pos.x(), 0.0, pos.x() - max(x1, x2))
            dy = max(min(y1, y2) - pos.y(), 0.0, pos.y() - max(y1, y2))
            if math.hypot(dx, dy) < best_d:
                best, best_d = seg, math.hypot(dx, dy)
        return best

    @staticmethod
    def _leader_moves_vertically(seg: tuple) -> bool:
        return seg[0] == 'rail' or (seg[0] == 'branch' and seg[7]['trunk'] is not None)

    def _apply_leader_drag(self, pos: QPointF):
        """拖曳引線：主橫線上下、垂直線左右、缺失的引出線沿缺失範圍移動；文字不動。"""
        kind, x1, y1, _x2, _y2, group, ann, geo = self._drag_leader
        tf, horiz = self._transform, self._horiz
        px_h, px_v = (tf.sy, tf.sx) if horiz else (tf.sx, tf.sy)
        d = pos - self._drag_callout_start_px
        x = max(4.0, min(float(self._canvas.width()) - 4.0, x1 + d.x()))
        y = max(4.0, min(float(self._canvas.height()) - 4.0, y1 + d.y()))
        members = self._leader_group(group)
        if kind == 'rail':
            set_line_value(members, horiz, 'rail', (geo['top'] - y) / max(px_v, 1e-6))
        elif kind == 'trunk':
            set_line_value(members, horiz, 'trunk', (x - geo['deck']) / max(px_h, 1e-6))
        elif kind == 'jog':
            gap = x - geo['x'] - geo['w'] if x1 > geo['x'] else geo['x'] - x
            set_line_value(members, horiz, 'rail', (geo['top'] - geo['rail']) / max(px_v, 1e-6))
            set_line_value(members, horiz, 'jog', max(3.0, gap) / max(px_h, 1e-6))
        else:
            wx, wy = tf.to_world(*((x1, y) if geo['trunk'] is not None else (x, y1)))
            across = (geo['trunk'] is not None) == horiz        # 沿缺失寬度方向（u）移動
            f = (wx - ann.x) / max(ann.width, 1e-6) if across else (wy - self._ann_display_y(ann)) / max(ann.height, 1e-6)
            ann.leader_line = {**ann.leader_line, 'u' if across else 'w': round(max(0.0, min(1.0, f)), 3)}

    def _stacked_offset(self, group: list[DefectAnnotation]) -> tuple[str, float, float]:
        """橫式：把目前畫在圖上方的位置（含自動排開者）換算成「上方＋偏移」。"""
        tx, rail, x_min, top = self._stacked_px[id(group[0])]
        tf = self._transform
        return 'top', (tx - x_min) / max(tf.sy, 1e-6), (top - 14.0 - rail) / max(tf.sx, 1e-6)

    def _freeze_auto_callouts(self):
        """橫式開始拖曳時，其他自動排開的說明先固定在目前位置，避免拖一則其他跟著跳動。"""
        if not self._horiz:
            return
        for _r, g in self._callout_rects:
            if id(g[0]) in self._stacked_px and leader_pos(lead_of(g, True), True)[0] == AUTO_SIDE:
                self._set_group_leader(g, *self._stacked_offset(g), done=False)

    def _flip_top_bottom(self, group: list[DefectAnnotation]):
        """橫式：上方的說明拖到缺失下方（或反向）時改接另一側引線，文字留在放開的位置。"""
        tf, crect = self._transform, next((r for r, g in self._callout_rects if g[0].id == group[0].id), None)
        side, dx, _dy = leader_pos(lead_of(group, True), True)
        if crect is None or side not in ('top', 'bottom'):
            return
        rects = [tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height) for a in group]
        top, bot = min(r.top() for r in rects), max(r.bottom() for r in rects)
        if side == 'top' and crect.top() > bot:
            self._set_group_leader(group, 'bottom', dx, (bot + 22.0 - crect.top() - 2.0) / max(tf.sx, 1e-6))
        elif side == 'bottom' and crect.bottom() < top:
            self._set_group_leader(group, 'top', dx, (top - 14.0 - crect.bottom() - 1.0) / max(tf.sx, 1e-6))

    def _flip_callout_side_if_crossed(self, group: list[DefectAnnotation]):
        """左側引線說明被拖過缺失到右方（或右側拖到左方）時改為另一側引線，並換算 leader_dx 讓文字留在放開的位置。"""
        tf = self._transform
        geom = getattr(self, '_callout_geom', None)
        if tf is None or geom is None or not group:
            return
        lead = group[0]
        side, _dx, ldy = leader_pos(lead_of(group, self._horiz), self._horiz)
        if self._horiz and side in ('top', 'bottom'):
            self._flip_top_bottom(group)
            return
        if side not in ('left', 'right'):
            return
        crect = next((r for r, g in self._callout_rects if g and g[0].id == lead.id), None)
        if crect is None:
            return
        xs = [tf.to_px(a.x + a.width / 2.0, self._ann_display_y(a) + a.height / 2.0).x() for a in group]
        btx = crect.left() + 4.0
        block_w = crect.width() - 8.0
        px_per_x = tf.sy if tf.rotation_deg in (90, 270) else tf.sx
        left_edge_px, right_edge_px, tx_default = geom
        # 文字仍壓在圖形上時直接歸到該側預設說明欄（換邊後畫布會為說明欄調整比例，公尺偏移不再對應原位置）
        if side == 'left' and btx - 3.0 > max(xs):
            new_side = 'right'
            new_dx = 0.0 if btx < right_edge_px + 20.0 else (btx - tx_default) / max(px_per_x, 1e-6)
        elif side == 'right' and btx + block_w + 4.0 < min(xs):
            new_side = 'left'
            new_dx = (0.0 if btx + block_w > left_edge_px - 20.0
                      else (btx - (left_edge_px - 36.0 - block_w)) / max(px_per_x, 1e-6))
        else:
            return
        new_dx = max(-15.0, min(15.0, snap_val(new_dx, 0.1)))
        self._set_group_leader(group, new_side, new_dx, ldy)

    def _handle_key(self, event) -> bool:
        """鍵盤快捷鍵：方向鍵微調（支援多選與跨出邊界）、Ctrl+方向鍵調寬高、Del 刪除框或延伸線、Ctrl+D 複製、Ctrl+Z/Y 復原、Esc 取消。"""
        key = event.key()
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            if key == Qt.Key.Key_Z:
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.redo_requested.emit()
                else:
                    self.undo_requested.emit()
                return True
            if key == Qt.Key.Key_Y:
                self.redo_requested.emit()
                return True
            if key == Qt.Key.Key_D and self._selected_id:
                self.duplicate_requested.emit()
                return True
        if key == Qt.Key.Key_Escape:
            if self._selected_id or self._selected_ids or self._selected_line_id:
                self._selected_id = ''
                self._selected_ids = []
                self._selected_line_id = ''
                self.selection_changed.emit('')
                self.multi_selection_changed.emit([])
                self._canvas.update()
                return True
            return False
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self._selected_id or self._selected_ids:
                self.delete_requested.emit()
                return True
            if self._selected_line_id:
                lid = self._selected_line_id
                self._selected_line_id = ''
                self.extension_line_deleted.emit(lid)
                self._canvas.update()
                return True

        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if key not in moves or not self._selected_id:
            return False
        tf = self._transform
        if tf is None:
            return False
        sel_set = set(self._selected_ids) | {self._selected_id}
        targets = [a for a in self.visible_items() if a.id in sel_set]
        if not targets:
            return False
        self.drag_started.emit()
        step = 0.01 if (mods & Qt.KeyboardModifier.ShiftModifier) else 0.05
        sdx, sdy = moves[key]
        if tf.rotation_deg == 90:
            dx, dy = (sdy, -sdx)
        elif tf.rotation_deg == 270:
            dx, dy = (-sdy, sdx)
        elif tf.flip_x:
            dx, dy = (-sdx, sdy)
        else:
            dx, dy = (sdx, sdy)
        mx, my = self._outer_margin(tf)
        for ann in targets:
            if mods & Qt.KeyboardModifier.ControlModifier:
                ann.width = round(max(0.10, min(max(0.10, tf.max_x_m + mx - ann.x), ann.width + dx * step)), 2)
                ann.height = round(max(0.10, min(max(0.10, tf.max_y_m + my - self.span_offset(ann) - ann.y), ann.height + dy * step)), 2)
            else:
                ann.x = round(max(-mx, min(tf.max_x_m + mx - ann.width, ann.x + dx * step)), 2)
                off = self.span_offset(ann)
                ann.y = round(max(-my - off, min(tf.max_y_m + my - off - ann.height, ann.y + dy * step)), 2)
            self._auto_component(ann, tf)
            self.rehome(ann)
        self.annotation_changed.emit(self._selected_id)
        self._canvas.update()
        return True

    def _collect_snap_edges(self, tf: WorldTransform, exclude_ids: set[str], base: float = 0.0) -> tuple[list[float], list[float]]:
        """收集目前圖面可供磁吸的構件邊緣（世界座標 m）：主梁／橫隔梁／護欄／橋緣／橋墩／相鄰標註。

        base＝拖曳中標註所屬橋跨的里程起點；全橋平面圖的邊緣換算成以它起算。"""
        xs: list[float] = [0.0, float(tf.max_x_m)]
        ys: list[float] = [-base, float(tf.max_y_m) - base]
        pm = self._plan_model
        if self._full_plan and self._span_plans:
            acc = -base
            for spm, sl in zip(self._span_plans, self._full_bridge_spans):
                sx_, sy_ = self._plan_snap_edges(spm, tf)
                xs.extend(sx_)
                ys.extend(y + acc for y in sy_)
                acc += sl
        elif pm is not None and self._view_kind in (VIEW_PLAN, 'plan_upper'):
            sx_, sy_ = self._plan_snap_edges(pm, tf)
            xs.extend(sx_)
            ys.extend(sy_)
        elif self.snap_edges_provider is not None:
            try:
                pxs, pys = self.snap_edges_provider()
                xs.extend(float(v) for v in (pxs or ()))
                ys.extend(float(v) for v in (pys or ()))
            except Exception:
                pass
        # 同圖面其他既有標註的四邊亦可對齊吸附
        for a in self.visible_items():
            if a.id not in exclude_ids:
                dy = self.span_offset(a) - base
                xs.extend([float(a.x), float(a.x + a.width)])
                ys.extend([float(a.y) + dy, float(a.y + a.height) + dy])
        return sorted({round(v, 3) for v in xs}), sorted({round(v, 3) for v in ys})

    def _plan_snap_edges(self, pm, tf: WorldTransform) -> tuple[list[float], list[float]]:
        """單跨平面圖的構件邊緣（y 以該跨起算）。"""
        xs: list[float] = []
        ys: list[float] = []
        fw = float(getattr(pm, 'full_width_m', 0.0) or tf.max_x_m)
        sl = float(getattr(pm, 'span_length_m', 0.0) or tf.max_y_m)
        xs.extend([0.0, fw])
        ys.extend([0.0, sl])
        rw = float(getattr(pm, 'railing_width_m', 0.0) or 0.0)
        if 0.01 < rw < fw / 2.0:
            xs.extend([rw, fw - rw])
        if self._view_kind == VIEW_PLAN:
            gy0 = float(getattr(pm, 'girder_y0_m', 0.0) or 0.0)
            gy1 = float(getattr(pm, 'girder_y1_m', sl) or sl)
            ys.extend([gy0, gy1])
            sc = float(getattr(pm, 'start_cap_m', 0.0) or 0.0)
            ec = float(getattr(pm, 'end_cap_m', 0.0) or 0.0)
            if sc > 0.01:
                ys.append(gy0 + sc)
            if ec > 0.01:
                ys.append(gy1 - ec)
            for g in (getattr(pm, 'girders', None) or ()):
                xs.extend([float(g.x_left), float(g.x_right)])
            for jx, jw in (getattr(pm, 'joints_x', None) or ()):
                xs.extend([float(jx), float(jx) + float(jw)])
            for d in (getattr(pm, 'diaphragms', None) or ()):
                ht = max(0.05, float(d.thickness_m or 0.2) / 2.0)
                ys.extend([max(gy0, float(d.y_center_m) - ht), min(gy1, float(d.y_center_m) + ht)])
        return xs, ys

    @staticmethod
    def _nearest_edge(val: float, edges: list[float], tol: float) -> float | None:
        best: float | None = None
        best_d = tol
        for e in edges:
            d = abs(val - e)
            if d <= best_d + 1e-9:
                best_d = d
                best = e
        return best

    def _snap_span(self, raw: float, size: float, edges: list[float], tol: float, step: float, guide):
        """整塊移動時以較近的一側吸附；回傳 (起點, 吸附線)。"""
        lo = self._nearest_edge(raw, edges, tol)
        hi = self._nearest_edge(raw + size, edges, tol)
        if lo is not None and (hi is None or abs(raw - lo) <= abs(raw + size - hi)):
            return lo, lo
        if hi is not None:
            return hi - size, hi
        return snap_val(raw, step), guide

    def _apply_drag(self, pos: QPointF, step: float):
        tf = self._transform
        ann = self._drag_ann
        if tf is None or ann is None:
            return
        wx, wy = tf.to_world(pos.x(), pos.y())
        dx = wx - self._drag_start_world[0]
        dy = wy - self._drag_start_world[1]
        ox, oy, ow, oh = self._drag_orig_box
        min_sz = 0.10
        mx, my = self._outer_margin(tf)
        off = self.span_offset(ann)             # 全橋平面圖：y 以所屬橋跨起算
        y_lo, y_hi = -my - off, tf.max_y_m + my - off

        # 構件邊緣吸附（預設開啟；按住 Alt 精調 step <= 0.015 時暫停磁吸）
        use_snap = bool(self.snap_to_edges) and step > 0.015
        snap_xs: list[float] = []
        snap_ys: list[float] = []
        tol_x = 0.0
        tol_y = 0.0
        if use_snap:
            excl = set(self._drag_multi_orig.keys()) | {ann.id}
            snap_xs, snap_ys = self._collect_snap_edges(tf, excl, off)
            px_per_x = tf.sy if tf.rotation_deg in (90, 270) else tf.sx
            px_per_y = tf.sx if tf.rotation_deg in (90, 270) else tf.sy
            tol_x = min(0.35, 10.0 / max(px_per_x, 1e-6))
            tol_y = min(0.35, 10.0 / max(px_per_y, 1e-6))
        guide_x: float | None = None
        guide_y: float | None = None

        nx, ny, nw, nh = ox, oy, ow, oh
        mode = self._drag_mode
        if mode == 'move':
            raw_x = ox + dx
            raw_y = oy + dy
            if use_snap:
                nx, guide_x = self._snap_span(raw_x, ow, snap_xs, tol_x, step, guide_x)
                ny, guide_y = self._snap_span(raw_y, oh, snap_ys, tol_y, step, guide_y)
            else:
                nx = snap_val(raw_x, step)
                ny = snap_val(raw_y, step)
            nx = max(-mx, min(tf.max_x_m + mx - ow, nx))
            ny = max(y_lo, min(y_hi - oh, ny))
            applied_dx = nx - ox
            applied_dy = ny - oy
            if len(self._drag_multi_orig) > 1:
                for other in self.visible_items():
                    if other.id != ann.id and other.id in self._drag_multi_orig:
                        o_x, o_y = self._drag_multi_orig[other.id]
                        other.x = round(max(-mx, min(tf.max_x_m + mx - other.width, o_x + applied_dx)), 2)
                        o_off = self.span_offset(other)
                        other.y = round(max(-my - o_off, min(tf.max_y_m + my - o_off - other.height, o_y + applied_dy)), 2)
                        self._auto_component(other, tf)
        else:
            if tf.rotation_deg == 90:
                wmode = ''.join({'l': 't', 'r': 'b', 't': 'r', 'b': 'l'}.get(c, c) for c in mode)
            elif tf.rotation_deg == 270:
                wmode = ''.join({'l': 'b', 'r': 't', 't': 'l', 'b': 'r'}.get(c, c) for c in mode)
            elif tf.flip_x:
                wmode = ''.join({'l': 'r', 'r': 'l'}.get(c, c) for c in mode)
            else:
                wmode = mode
            if 'l' in wmode:
                right = ox + ow
                raw_l = ox + dx
                el = self._nearest_edge(raw_l, snap_xs, tol_x) if use_snap else None
                if el is not None and el <= right - min_sz:
                    nx = el
                    guide_x = el
                else:
                    nx = snap_val(raw_l, step)
                nx = max(-mx, min(right - min_sz, nx))
                nw = max(min_sz, round(right - nx, 2))
            if 'r' in wmode:
                raw_r = ox + ow + dx
                er = self._nearest_edge(raw_r, snap_xs, tol_x) if use_snap else None
                if er is not None and er >= ox + min_sz:
                    nw = er - ox
                    guide_x = er
                else:
                    nw = snap_val(ow + dx, step)
                nw = max(min_sz, min(max(min_sz, tf.max_x_m + mx - ox), nw))
            if 'b' in wmode:
                top = oy + oh
                raw_b = oy + dy
                eb = self._nearest_edge(raw_b, snap_ys, tol_y) if use_snap else None
                if eb is not None and eb <= top - min_sz:
                    ny = eb
                    guide_y = eb
                else:
                    ny = snap_val(raw_b, step)
                ny = max(y_lo, min(top - min_sz, ny))
                nh = max(min_sz, round(top - ny, 2))
            if 't' in wmode:
                raw_t = oy + oh + dy
                et = self._nearest_edge(raw_t, snap_ys, tol_y) if use_snap else None
                if et is not None and et >= oy + min_sz:
                    nh = et - oy
                    guide_y = et
                else:
                    nh = snap_val(oh + dy, step)
                nh = max(min_sz, min(max(min_sz, y_hi - oy), nh))

        self._active_snap_guides = (guide_x, None if guide_y is None else guide_y + off)
        ann.x = round(nx, 2)
        ann.y = round(ny, 2)
        ann.width = round(nw, 2)
        ann.height = round(nh, 2)
        self._auto_component(ann, tf)
        self.annotation_changed.emit(ann.id)
        self._canvas.update()
