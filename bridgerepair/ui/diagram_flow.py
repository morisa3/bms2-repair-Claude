"""製圖區的水流方向：各圖面方向、位置與選單同步。"""
from __future__ import annotations

from ..core.flow import (
    FLOW_CHOICES, FLOW_L2R, FLOW_NONE, FLOW_R2L, mirror_flow_direction, normalize_flow_direction, normalize_plan_flows,
    plan_flow_key, plan_flow_of, rotate_flow_direction, side_flow_tag,
)
from ..core.leader_layout import is_horizontal
from .diagram_tabs import TAB_GIRDER_SIDE, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

_FLOW_ALL, _FLOW_CLEAR = '#all', '#none'       # 水流選單的動作項目（不是方向）


class FlowDirectionMixin:
    """水流方向。"""

    def flow_direction(self) -> str:
        return self._flow_direction

    def flow_direction_upper(self) -> str:
        return self._flow_direction_upper

    def flow_direction_lower(self) -> str:
        return self._flow_direction_lower

    def flow_offset_rel(self) -> tuple[float, float]:
        return self._flow_offset

    def _sync_flow_widgets(self):
        """依目前分頁與平面圖（圖層×跨別）同步轉向、水流下拉選單與各畫布的水流顯示。"""
        if not all(hasattr(self, k) for k in ('plan_layer_box', 'plan_canvas', 'bridge_canvas', 'pier_canvas', 'side_canvas')):
            return
        self._sync_plan_rotation()
        plan_fd, plan_off = self._current_plan_flow()
        elev_fd = self._flow_direction
        self._refresh_flow_box()
        self.plan_canvas.set_flow_direction(plan_fd)
        self.plan_canvas.set_flow_offset_rel(plan_off)
        for c in (self.bridge_canvas, self.pier_canvas, self.side_canvas, self.side_canvas_right, self.plan_side_canvas):
            c.set_flow_direction(elev_fd)

    def _drawn_flows(self) -> dict[str, str]:
        """各圖面目前的水流方向 {圖面鍵: 方向}（空白＝未標示）：每張平面圖，加上立面與側視圖共用的 'elevation'。"""
        spans = max(1, int(getattr(self._plan_model, 'span_count', 1) or 1))
        out = {'elevation': self._flow_direction}
        for i in range(self.plan_layer_box.count()):
            d = str(self.plan_layer_box.itemData(i) or 'lower')
            upper, part = d == 'upper', d.split(':', 1)[1] if ':' in d else ''
            for n in range(0 if spans > 1 else 1, spans + 1):
                key = plan_flow_key(upper, part, n)
                out[key] = plan_flow_of(self._plan_flows, key, self._flow_direction_upper if upper else self._flow_direction_lower)[0]
        return out

    def _flow_as_seen(self, fd: str) -> str:
        """選單文字用：目前畫面上看到的方向（平面圖計入轉向；A1 橋台、橋墩背面左右相反）。"""
        tab = self.diagram_tabs.currentIndex()
        if tab == TAB_PLAN:
            return rotate_flow_direction(fd, int(self.plan_rot_box.currentData() or 0))
        if tab == TAB_SECTION and self.bridge_canvas.is_mirrored or tab == TAB_PIER and self.pier_is_back():
            return mirror_flow_direction(fd)
        return fd

    def _refresh_flow_box(self):
        """水流選單：任一圖面選過方向後，其他圖面只能選「未標示」或同一個方向（文字依目前畫面看到的方向）。"""
        tab = self.diagram_tabs.currentIndex()
        in_plan = tab == TAB_PLAN
        flows = self._drawn_flows()
        cur = self._current_plan_flow()[0] if in_plan else self._flow_direction
        others = {fd for key, fd in flows.items() if fd and key != (self._plan_flow_key() if in_plan else 'elevation')}
        names = dict(FLOW_CHOICES)
        across = (FLOW_L2R, FLOW_R2L)
        items = []
        for fd in names:
            seen = self._flow_as_seen(fd)
            if fd and fd != cur and (fd not in others if others else not in_plan and fd not in across):
                continue
            if fd and not in_plan and fd not in across:
                text = '水流：沿橋軸方向（立面圖、側視圖不標示）'
            elif fd and (tab in (TAB_SIDE, TAB_GIRDER_SIDE) or tab == TAB_PIER and self.pier_side()):
                text = f'水流：左側視圖{side_flow_tag(fd, "left")}／右側視圖{side_flow_tag(fd, "right")}'
            else:
                text = names[seen]
            items.append((list(names).index(seen), text, fd))
        items = [i[1:] for i in sorted(items)]
        if cur and any(fd != cur for fd in flows.values()):
            items.append(('⇉ 全部圖面都標示這個方向', _FLOW_ALL))
        if cur or others:
            items.append(('✕ 全部圖面取消標示（可重新選方向）', _FLOW_CLEAR))
        box = self.flow_dir_box
        tip = '標註水流方向，同步匯出 DXF。每張平面圖可各自決定要不要標示；橫斷面、橋墩立面與側視圖共用一個設定。'
        if len(others | ({cur} if cur else set())) > 1:
            tip += '\n⚠ 目前各圖面的方向不一致：切到方向正確的圖面，選「全部圖面都標示這個方向」即可統一。'
        elif others:
            tip += '\n其他圖面已選過方向，這裡只能選同一個方向；要改方向請先選「全部圖面取消標示」。'
        box.setToolTip(tip)
        box.blockSignals(True)
        if [(box.itemText(i), box.itemData(i)) for i in range(box.count())] != items:
            box.clear()
            for text, fd in items:
                box.addItem(text, fd)
        box.setCurrentIndex(max(0, box.findData(cur)))
        box.blockSignals(False)

    def set_all_flows(self, flow_dir: str):
        """所有圖面一起標示同一個方向，或一起取消（空白）；各圖拖曳過的位置保留。"""
        fd = normalize_flow_direction(flow_dir)
        self._flow_direction = self._flow_direction_upper = self._flow_direction_lower = fd
        for v in self._plan_flows.values():
            v['dir'] = fd
        self._sync_flow_widgets()
        self.annotations_changed.emit(list(self._annotations))

    def plan_flows(self) -> dict[str, dict]:
        return normalize_plan_flows(self._plan_flows)

    def _plan_flow_key(self) -> str:
        """目前平面圖的水流設定鍵：上構／下構／構件圖面 × 跨別（全橋＝0）。"""
        span = 0 if self.span_box.currentData() == 0 else self.current_span_index()
        return plan_flow_key(self._plan_layer() == 'upper', self._plan_part(), span)

    def _current_plan_flow(self) -> tuple[str, tuple[float, float]]:
        upper = self._plan_layer() == 'upper'
        return plan_flow_of(self._plan_flows, self._plan_flow_key(),
                            self._flow_direction_upper if upper else self._flow_direction_lower, self._flow_offset,
                            horiz=is_horizontal(self.plan_rot_box.currentData()))

    def _on_plan_flow_dragged(self, dx: float, dy: float):
        """拖曳水流圖示：位置只記在目前這張平面圖的目前方向（直式、橫式各一組）。"""
        horiz = is_horizontal(self.plan_rot_box.currentData())
        self._set_flow_offset([dx, dy], horiz)
        if not self.plan_canvas.overlay.callout_groups():
            self._mark_plan_done(horiz, True)
        self._refresh_plan_dir_btn()
        self.annotations_changed.emit(list(self._annotations))

    def _set_flow_offset(self, offset: list[float], horiz: bool):
        key, upper = self._plan_flow_key(), self._plan_layer() == 'upper'
        both = [list(plan_flow_of(self._plan_flows, key, '', self._flow_offset, horiz=h)[1]) for h in (False, True)]
        both[horiz] = list(offset)              # 另一個方向維持原位
        fd = plan_flow_of(self._plan_flows, key, self._flow_direction_upper if upper else self._flow_direction_lower)[0]
        self._plan_flows[key] = {'dir': fd, 'offset': both[0], **({'offset_h': both[1]} if both[1] != both[0] else {})}

    def set_flow_direction(self, flow_dir: str, *, emit: bool = True, scope: str = 'auto'):
        """設定水流方向：平面圖分頁只改目前這張圖（圖層×跨別）；其他分頁更新立面共用水流。

        scope＝upper／lower／all 為整層設定，並清除該層各圖的個別設定。
        """
        fd = normalize_flow_direction(flow_dir)
        if scope == 'auto' and self.diagram_tabs.currentIndex() == TAB_PLAN:
            prev_fd, _off = self._current_plan_flow()
            # 選擇「未標示」或從「未標示」重新選擇方向時，水流圖示回到正中間
            key = self._plan_flow_key()
            both = [[0.0, 0.0] if FLOW_NONE in (fd, prev_fd) else list(plan_flow_of(self._plan_flows, key, '', self._flow_offset, horiz=h)[1])
                    for h in (False, True)]
            self._plan_flows[key] = {'dir': fd, 'offset': both[0], **({'offset_h': both[1]} if both[1] != both[0] else {})}
        else:
            layers = {'upper': ('upper',), 'lower': ('lower',), 'all': ('upper', 'lower')}.get(scope, ())
            if scope not in ('upper', 'lower'):
                self._flow_direction = fd
            for name in layers:
                setattr(self, f'_flow_direction_{name}', fd)
                self._plan_flows = {k: v for k, v in self._plan_flows.items() if not k.startswith(name)}
        self._sync_flow_widgets()
        if emit:
            self.annotations_changed.emit(list(self._annotations))

    def set_crossover(self, text: str):
        self.plan_canvas.set_crossover(text)

    def _on_flow_dir_changed(self, _idx: int):
        fd = str(self.flow_dir_box.currentData() or FLOW_NONE)
        if fd == _FLOW_CLEAR:
            return self.set_all_flows(FLOW_NONE)
        if fd == _FLOW_ALL:
            return self.set_all_flows(self._current_plan_flow()[0] if self.diagram_tabs.currentIndex() == TAB_PLAN else self._flow_direction)
        self.set_flow_direction(fd, emit=True, scope='auto')
