"""製圖區的橋面板平面圖：分層、方向與各跨切換。"""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QPushButton, QVBoxLayout, QWidget

from ..core.flow import FLOW_NONE, plan_flow_key
from ..core.annotations import PART_SLAB, plan_lower_text, plan_part_of, plan_parts_for, PLAN_VIEWS, VIEW_PLAN_UPPER
from ..core.diaphragm import compute_deck_plan_model, DeckPlanModel
from ..core.leader_layout import is_group_done, is_horizontal, mark_leader_done, migrate_leader_orientation
from ..core.girder_specs import fmt_num
from .deck_plan_canvas import DeckPlanCanvas
from .diagram_tabs import TAB_GIRDER_SIDE, TAB_PLAN, TAB_SIDE
from .info_bar import CTRL_H, InfoBar
from .side_view_canvas import SideElevationCanvas
from .wheel_guard import WheelSafeCombo
from .zoom_area import ZoomArea


class PlanViewMixin:
    """橋面板平面圖。"""

    def _build_plan_tab(self):
        """Tab 1：橋面板平面圖（下構：主梁＋橫隔梁／上構：路面＋護欄），下方可同步顯示左／右側視圖。"""
        plan_page = QWidget()
        plan_lay = QVBoxLayout(plan_page)
        plan_lay.setContentsMargins(0, 4, 0, 0)
        plan_lay.setSpacing(5)
        self.plan_status_frame = InfoBar('請選擇橋梁檢視橋面板與橫隔梁平面圖')
        self.plan_status_lbl = self.plan_status_frame.label
        self.plan_layer_box = WheelSafeCombo()
        self.plan_layer_box.setToolTip('上構（路面／護欄）與下構各構件分張標註：下構各構件圖面只列該構件的缺失，出圖排版可分別插入')
        self._plan_parts: list[str] = []
        self._fill_plan_layer_box([])
        self.plan_layer_box.setCurrentIndex(1)
        self.plan_layer_box.currentIndexChanged.connect(self._on_plan_layer_changed)
        self.plan_rot_box = WheelSafeCombo()
        self.plan_rot_box.addItem('↕ 直向 0° (A1在下)', 0)
        self.plan_rot_box.addItem('↔ 橫向 90° (A1在右)', 90)
        self.plan_rot_box.addItem('↔ 橫向 270° (A1在左)', 270)
        self.plan_rot_box.setToolTip('切換目前這張平面圖的方向（每張圖各自獨立）：直向 0°、橫向 90°（A1在右）、橫向 270°（A1在左），皆可於旋轉後直接標註')
        self.plan_rot_box.currentIndexChanged.connect(self._on_plan_rot_changed)
        self.plan_dir_btn = QPushButton('⇄ 直式')
        self.plan_dir_btn.clicked.connect(self.toggle_plan_direction)
        self.plan_dir_done_chk = QCheckBox('本方向已排好')
        self.plan_dir_done_chk.setToolTip('引線說明與水流方向在目前方向的位置已確認（自動排開的結果可直接用時，勾選即可）；\n'
                                          '拖曳過說明文字會自動算排好，之後新增的標註會再變回未排')
        self.plan_dir_done_chk.clicked.connect(self._on_plan_dir_done)
        self.plan_status_frame.add(self.plan_dir_btn, self.plan_dir_done_chk, self.plan_rot_box, self.plan_layer_box, self._make_save_btn())
        plan_lay.addWidget(self.plan_status_frame)
        self.plan_canvas = DeckPlanCanvas()
        self.plan_zoom = ZoomArea(self.plan_canvas)
        # v4.40.003：移除平面圖下方同步側視預覽以最大化平面圖版面（保留隱藏 stub 維持既有屬性相容）
        self.plan_side_canvas = SideElevationCanvas()
        self.plan_side_canvas.overlay.set_enabled(False)
        self.plan_side_canvas.hide()
        plan_lay.addWidget(self.plan_zoom, 1)
        self.diagram_tabs.addTab(plan_page, '🗺 橋跨平面圖')

    def _fill_plan_layer_box(self, parts: list[str]):
        """平面圖選單：上構、下構（全部構件）與各構件圖面；選項資料＝upper、lower、lower:構件。"""
        box = self.plan_layer_box
        cur = str(box.currentData() or 'lower')
        items = [('上構：路面＋護欄', 'upper'), (f'下構：{plan_lower_text(parts)}', 'lower')]
        items += [(f'下構：{p}', f'lower:{p}') for p in parts]
        self._plan_parts = list(parts)
        if items == [(box.itemText(i), box.itemData(i)) for i in range(box.count())]:
            return
        box.blockSignals(True)
        box.clear()
        for t, d in items:
            box.addItem(t, d)
        box.setCurrentIndex(max(1, box.findData(cur)) if cur != 'upper' else 0)
        box.blockSignals(False)

    def _plan_layer(self) -> str:
        return 'upper' if self.plan_layer_box.currentData() == 'upper' else 'lower'

    def _plan_part(self) -> str:
        """下構平面圖目前的構件圖面（主梁、橫隔梁、橋面板、頂板、底板）；空白＝全部構件。"""
        d = str(self.plan_layer_box.currentData() or '')
        return d.split(':', 1)[1] if ':' in d else ''

    def _on_plan_layer_changed(self, _idx: int = 0):
        self._selected_ann_id, self._selected_ann_ids = '', []
        self.plan_canvas.set_layer_mode(self._plan_layer())
        self.plan_canvas.set_part(self._plan_part())
        self._emit_plan_flange()
        self._sync_flow_widgets()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def plan_pci_flange(self) -> str:
        """預力 I 梁仰視寬度：橋面板圖面用板底寬 GTF，其餘用梁底寬 GBF。"""
        return 'gtf' if self._plan_part() == PART_SLAB else 'gbf'

    def _emit_plan_flange(self):
        mode = str(getattr(self._plan_model, 'pci_flange_mode', '') or '')
        if mode and mode != self.plan_pci_flange():
            self.plan_pci_flange_changed.emit(self.plan_pci_flange())

    def _on_plan_rot_changed(self, _idx: int):
        deg = int(self.plan_rot_box.currentData() or 0)
        self._plan_rots[self._plan_flow_key()] = deg
        if deg:
            self._plan_last_h[self._plan_flow_key()] = deg
        self._sync_flow_widgets()           # 轉向與水流位置都改為這個方向的
        self.annotations_changed.emit(list(self._annotations))      # 只切換方向、沒有改標註時也要存檔

    def toggle_plan_direction(self):
        """直式／橫式切換：引線說明各有一組位置（橫式記得上次用 90° 或 270°）。"""
        cur = int(self.plan_rot_box.currentData() or 0)
        want = 0 if cur else self._plan_last_h.get(self._plan_flow_key(), 90)
        self.plan_rot_box.setCurrentIndex(self.plan_rot_box.findData(want))

    def plan_direction_state(self) -> tuple[bool, bool] | None:
        """目前平面圖 (直式排好, 橫式排好)；沒有可排的內容＝None。"""
        groups = self.plan_canvas.overlay.callout_groups()
        if groups:
            return tuple(all(is_group_done(g, h) for g in groups) for h in (False, True))
        # 只有水流方向或橋面清理（置中說明）的圖沒有引線可排，另記在這張圖上
        if self._current_plan_flow()[0] == FLOW_NONE and not self.plan_canvas.overlay.visible_items():
            return None
        done = self._plan_done.get(self._plan_flow_key(), '')
        return 'v' in done, 'h' in done

    def _mark_plan_done(self, horiz: bool, on: bool):
        """記下目前這張圖（沒有引線說明者）在該方向是否排好。"""
        key, c = self._plan_flow_key(), 'h' if horiz else 'v'
        marks = set(self._plan_done.get(key, '')) - {c} | ({c} if on else set())
        self._plan_done[key] = ''.join(sorted(marks))

    def _on_plan_dir_done(self, on: bool):
        self._push_undo()
        horiz = is_horizontal(self.plan_rot_box.currentData())
        groups = self.plan_canvas.overlay.callout_groups()
        for g in groups:
            for a in g:
                mark_leader_done(a, horiz, bool(on))
        if not groups:
            self._mark_plan_done(horiz, bool(on))
        self._refresh_plan_dir_btn()
        self.annotations_changed.emit(list(self._annotations))

    def _refresh_plan_dir_btn(self):
        """切換鈕顏色：淺紅＝兩個方向都沒排、淡黃＝排好一個、綠＝都排好；沒有可排的內容＝灰。"""
        horiz = is_horizontal(self.plan_rot_box.currentData())
        st = self.plan_direction_state()
        n = -1 if st is None else sum(st)
        bg, edge = {-1: ('#eef1f5', '#c3ccd8'), 0: ('#fde0e0', '#e39a9a'), 1: ('#fff3c4', '#dcbc55'), 2: ('#cfeed8', '#6fb98a')}[n]
        mark = '' if st is None else f'　直{"✓" if st[0] else "✗"} 橫{"✓" if st[1] else "✗"}'
        self.plan_dir_btn.setText(f'⇄ {"橫式" if horiz else "直式"}{mark}')
        self.plan_dir_btn.setStyleSheet(f'QPushButton{{background:{bg}; border:1px solid {edge}; color:#1f2937; '
                                        f'border-radius:6px; padding:0 9px; min-width:0px; min-height:{CTRL_H - 2}px; max-height:{CTRL_H - 2}px; font-weight:bold;}}')
        tip = {-1: '本圖沒有引線說明或水流方向', 0: '直式、橫式都還沒排好', 1: f'{"橫式" if st and st[0] else "直式"}還沒排好', 2: '直式、橫式都排好了'}[n]
        self.plan_dir_btn.setToolTip(f'按一下切換直式／橫式；引線說明與水流方向在兩個方向各存一組位置，出圖排版會自動套用。\n目前：{tip}')
        self.plan_dir_done_chk.blockSignals(True)
        self.plan_dir_done_chk.setEnabled(st is not None)
        self.plan_dir_done_chk.setChecked(bool(st and st[int(horiz)]))
        self.plan_dir_done_chk.blockSignals(False)

    def _plan_rotation_of(self, key: str) -> int:
        return self._plan_rots.get(key, self._plan_rotation)

    def _migrate_leader_orientation(self):
        """v5.70 以前引線說明只有一組位置：依該圖目前的方向歸到直式或橫式。"""
        def horizontal(a) -> bool:
            if a.view not in PLAN_VIEWS:
                return False
            upper = a.view == VIEW_PLAN_UPPER
            part = '' if upper else plan_part_of(a, self._plan_parts)
            keys = [plan_flow_key(upper, p, a.span_index) for p in dict.fromkeys((part, ''))]
            return is_horizontal(next((self._plan_rots[k] for k in keys if k in self._plan_rots), self._plan_rotation))
        if migrate_leader_orientation(self._annotations, horizontal):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self.annotations_changed.emit(list(self._annotations)))

    def _sync_plan_rotation(self):
        """轉向選單與畫布改為目前這張平面圖（圖層×跨別）自己的轉向。"""
        idx = max(0, self.plan_rot_box.findData(self._plan_rots.get(self._plan_flow_key(), self._plan_rotation)))
        self.plan_rot_box.blockSignals(True)
        self.plan_rot_box.setCurrentIndex(idx)
        self.plan_rot_box.blockSignals(False)
        deg = int(self.plan_rot_box.currentData() or 0)
        if self.plan_canvas.rotation() != deg:
            self.plan_canvas.set_rotation(deg)
        self._refresh_plan_dir_btn()

    def _set_full_bridge_spans(self, spans):
        """全橋／單跨模式同步給平面圖、橋跨側視圖與主梁兩側視圖。"""
        for c in (self.side_canvas, self.side_canvas_right, self.girder_left_canvas, self.girder_right_canvas):
            c.set_full_bridge_spans(spans)
        n = len(spans or [])
        self.plan_canvas.set_full_bridge_spans(spans, [self.span_plan(i) for i in range(1, n + 1)] if n >= 2 else [])
        if n >= 2:
            self.plan_status_lbl.setText(f'全橋 S1～S{n}（橋台 A1→橋台 A2，L={fmt_num(sum(spans), 2)}m）｜各跨 '
                                         + '＋'.join(fmt_num(x, 2) for x in spans) + ' m')

    def span_plan(self, no: int) -> DeckPlanModel:
        """指定橋跨的平面模型。"""
        cur = self._plan_model
        if no == cur.span_index:
            return cur
        if self._span_plan_of is not None:
            return self._span_plan_of(no)
        return compute_deck_plan_model(self._model, None, span_index=no, span_count=cur.span_count, span_lengths=self._span_lengths_cache,
                                       pci_flange=self.plan_pci_flange())

    def plan_for(self, ann) -> DeckPlanModel:
        """標註所屬橋跨的平面模型（全橋平面圖時各跨不同）。"""
        return self.plan_canvas.overlay.plan_for(ann) or self._plan_model if ann.view in PLAN_VIEWS else self._plan_model

    def _update_span_box_visible(self):
        self.span_box.setVisible(self.diagram_tabs.currentIndex() in (TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE)
                                 and self.span_box.count() > 1)

    @staticmethod
    def _find_same_girder(box, prev: str) -> int:
        """換跨後找同一支主梁（1G2 → 2G2）；找不到回傳第一項。"""
        idx = box.findData(prev)
        if idx < 0 and prev:
            num = prev.lstrip('0123456789')
            idx = next((k for k in range(box.count()) if str(box.itemData(k) or '').lstrip('0123456789') == num), -1)
        return max(0, idx)

    def _on_span_box_changed(self, _idx: int):
        data = self.span_box.currentData()
        if data == 0:
            spans = getattr(self, '_span_lengths_cache', [])
            self._set_full_bridge_spans(spans)
            self._sync_flow_widgets()
            if self._plan_model.span_index != 1:
                self.span_index_changed.emit(1)
            self._sync_overlays()
            self._refresh_wrap_strips()
            return
        self._set_full_bridge_spans([])
        if data:
            self.span_index_changed.emit(int(data))
            self._sync_flow_widgets()
            self._sync_overlays()
            self._refresh_wrap_strips()

    def set_plan_model(self, plan: DeckPlanModel, span_lengths: list[float] | None = None, *, plan_of=None):
        """plan_of(跨號)：取得其他跨的平面模型（全橋下構平面圖合併各跨）。"""
        self._plan_model = plan
        self._span_plan_of = plan_of
        parts = plan_parts_for(self._model, plan)
        self._fill_plan_layer_box(parts)
        self.plan_canvas.set_part(self._plan_part())
        if hasattr(self, 'layout_composer'):
            self.layout_composer.set_plan_parts(parts)
        self.plan_canvas.set_model(plan)
        self.side_canvas.set_models(self._model, plan)
        self.side_canvas_right.set_models(self._model, plan)
        self.plan_side_canvas.set_models(self._model, plan)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_models(self._model, plan)
            self.girder_right_canvas.set_models(self._model, plan)
            self.girder_left_canvas.set_show_railing(False)
            self.girder_right_canvas.set_show_railing(False)
            self._sync_local_detail_options_for_model(self._model)
            g_only = [(f'主梁 {g.code}', g.code) for g in (plan.girders or [])]
            cur_go = [(self.girder_only_box.itemText(k), self.girder_only_box.itemData(k)) for k in range(self.girder_only_box.count())]
            if g_only != cur_go:
                prev_go = str(self.girder_only_box.currentData() or '')
                self.girder_only_box.blockSignals(True)
                self.girder_only_box.clear()
                for lbl, val in g_only:
                    self.girder_only_box.addItem(lbl, val)
                self.girder_only_box.setCurrentIndex(self._find_same_girder(self.girder_only_box, prev_go))
                self.girder_only_box.blockSignals(False)
            self._on_girder_only_changed()
        g_items = [('全橋外側', '')] + [(f'主梁 {g.code}', g.code) for g in (plan.girders or [])]
        cur_g = [(self.side_girder_box.itemText(k), self.side_girder_box.itemData(k)) for k in range(self.side_girder_box.count())]
        if g_items != cur_g:
            prev_g = str(self.side_girder_box.currentData() or '')
            self.side_girder_box.blockSignals(True)
            self.side_girder_box.clear()
            for lbl, val in g_items:
                self.side_girder_box.addItem(lbl, val)
            self.side_girder_box.setCurrentIndex(self._find_same_girder(self.side_girder_box, prev_g))
            self.side_girder_box.blockSignals(False)
            cur_code = str(self.side_girder_box.currentData() or '')
            self.side_canvas.set_girder_code(cur_code)
            self.side_canvas_right.set_girder_code(cur_code)
        # 同步跨號切換器
        sc = max(1, plan.span_count)
        self._span_lengths_cache = [
            float(span_lengths[i - 1]) if (span_lengths and len(span_lengths) >= i) else float(plan.span_length_m or 15.0)
            for i in range(1, sc + 1)
        ]
        new_items = []
        if sc >= 2:
            full_lbl = '全橋側視圖' if self.diagram_tabs.currentIndex() in (TAB_SIDE, TAB_GIRDER_SIDE) else '全橋平面圖'
            new_items.append((f'{full_lbl} (S1～S{sc}, {fmt_num(sum(self._span_lengths_cache), 1)}m)', 0))
        for i in range(1, sc + 1):
            sl = self._span_lengths_cache[i - 1]
            a_lbl = 'A1' if i == 1 else f'P{i - 1}'
            b_lbl = 'A2' if i == sc else f'P{i}'
            new_items.append((f'第 {i} 跨 {a_lbl}→{b_lbl} (S{i}, {fmt_num(sl, 1)}m)', i))
        cur_items = [(self.span_box.itemText(k), self.span_box.itemData(k)) for k in range(self.span_box.count())]
        if new_items != cur_items:
            was_full = self.span_box.currentData() == 0
            self.span_box.blockSignals(True)
            self.span_box.clear()
            for lbl, val in new_items:
                self.span_box.addItem(lbl, val)
            idx = self.span_box.findData(0 if was_full and sc >= 2 else plan.span_index)
            self.span_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.span_box.blockSignals(False)
        full_spans = self._span_lengths_cache if self.span_box.currentData() == 0 else []
        self.plan_status_lbl.setText(plan.note or '橋面板平面圖')
        self._set_full_bridge_spans(full_spans)
        self._update_span_box_visible()
        self._sync_flow_widgets()
        self._refresh_abut_canvas()
        self._refresh_wrap_strips()
