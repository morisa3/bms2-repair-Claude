"""斷面規則與圖面連動：由表單欄位推算斷面、橫隔梁、橋墩、橋台並更新製圖區。"""
from __future__ import annotations

from PySide6.QtWidgets import QLineEdit, QMenu, QMessageBox

from ..core.abutment import abutment_anti_fall, compute_abutment_model, format_abutment_spec, plan_support_kwargs
from ..core.diaphragm import compute_deck_plan_model, format_diaphragm_spec
from ..core.pier import compute_pier_model, format_pier_spec, parse_clearance_m
from ..core.section import (
    auto_distribute_widths, classify_section_kind, compute_section_model, hidden_section_fields, is_box_culvert,
    KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER, max_span_from_text, parse_span_distribution,
    RAILING_BLOCK_SPACED, RAILING_OPEN_OLD, SectionModel, spacing_from_cantilever,
)
from ..core.widened_spec import (
    build_default_widened_spec, format_widened_spec, is_solid_slab, ORIGIN_LEFT, parse_section_group,
    parse_widened_spec, to_float,
)
from ..core.girder_specs import build_pci_spec, fmt_num, format_pci_dimensions
from .overview_form import _ABUT_GROUP, _DIAPHRAGM_GROUP, _RAIL_GROUP
from .diagram_tabs import TAB_ABUT, TAB_PIER, TAB_PLAN, TAB_SIDE


def _parse_span_lengths(dist_text: str, total_len: str, spans_text: str, data=None) -> tuple[int, list[float]]:
    """解析橋梁總跨數與各跨跨長清單（供橋面板平面圖跨號切換與跨長標註使用）。"""
    lengths: list[float] = []
    if data is not None and getattr(data, 'basic', None):
        raw_dist = (data.basic or {}).get('distribution') or []
        for x in raw_dist:
            v = to_float(x)
            if v and v > 0:
                lengths.append(v)
    if not lengths and dist_text:
        lengths = parse_span_distribution(dist_text, spans_text)
    sc_val = to_float(spans_text)
    sc = max(1, int(round(sc_val))) if (sc_val and sc_val >= 1) else max(1, len(lengths))
    if not lengths:
        tl = to_float(total_len)
        one = round(tl / sc, 2) if (tl and tl > 0) else 15.0
        lengths = [one] * sc
    elif len(lengths) < sc:
        lengths.extend([lengths[-1]] * (sc - len(lengths)))
    return sc, lengths


class OverviewSectionMixin:
    """表單與製圖區的連動。"""

    # ------------------------------------------------------------ 斷面規則與即時繪圖聯動

    def _text_of_key(self, key: str) -> str:
        w = self._by_key.get(key)
        return self._widget_text(w) if w is not None else ''

    def _set_text_of_key(self, key: str, text: str):
        w = self._by_key.get(key)
        if w is None:
            return
        if self._widget_text(w) == text:
            return
        prev = self._syncing_fields
        self._syncing_fields = True
        try:
            self._restore_widget_val(w, text)
        finally:
            self._syncing_fields = prev

    def current_form_values(self) -> dict[str, str]:
        """回傳目前畫面所有欄位的即時值（供 cad.json 等使用）。"""
        return self._current_form_values()

    def _current_form_values(self) -> dict[str, str]:
        vals = {k: self._widget_text(w) for k, w in self._by_key.items()}
        # 斷面分組尚未按「✓ 套用」前，仍以已確認的分組計算斷面，避免打字中途誤觸
        if self._group_edit is not None:
            vals['section_group'] = self._applied_section_group
        if self._single_origin_box is not None:
            vals['girder_origin'] = str(self._single_origin_box.currentData() or ORIGIN_LEFT)
        if self._current_bridge:
            for k, v in self._current_bridge.values.items():
                vals.setdefault(k, v)
        # 網站「最低橋／箱涵下淨高」：箱涵尚無本期淨高時的繪圖備援
        site = ((self._current_data.scan_basic if self._current_data else None) or {}).get('values') or {}
        vals['site_clear_height'] = str(site.get('height_below') or '')
        return vals

    def _populate_group_presets(self, menu: QMenu):
        menu.clear()
        n = int(round(to_float(self._text_of_key('girder_count')) or 0))
        presets: list[tuple[str, str]] = []
        if n >= 3:
            left = n // 2
            right = n - left
            presets.append((f'{left}+{right}（左側擴建 {left} 支＋原橋 {right} 支）', f'{left}+{right}'))
            if left != right:
                presets.append((f'{right}+{left}（原橋 {right} 支＋右側擴建 {left} 支）', f'{right}+{left}'))
            if n >= 5:
                presets.append((f'1+{n - 2}+1（雙側各擴建 1 支）', f'1+{n - 2}+1'))
            if n >= 6:
                presets.append((f'2+{n - 4}+2（雙側各擴建 2 支）', f'2+{n - 4}+2'))
            presets.append((f'0+{n}（左側實心板擴建＋原橋 {n} 支）', f'0+{n}'))
            presets.append((f'{n}+0（原橋 {n} 支＋右側實心板擴建）', f'{n}+0'))
        else:
            presets = [
                ('2+3（5 支梁：左 2 ＋ 右 3）', '2+3'),
                ('3+2（5 支梁：左 3 ＋ 右 2）', '3+2'),
                ('0+3（左側實心板擴建 ＋ 右 3 支梁）', '0+3'),
                ('1+3+1（雙側擴建）', '1+3+1'),
            ]
        for label, val in presets:
            menu.addAction(label, lambda _checked=False, v=val: self._apply_group_preset(v))
        menu.addSeparator()
        menu.addAction('✕ 取消分組（還原單一斷面）', lambda: self._apply_group_preset(''))

    def _apply_group_preset(self, group_text: str):
        if self._group_edit is None:
            return
        self._group_edit.setText(group_text)
        self._apply_section_group()

    def _on_group_text_edited(self, _text: str = ''):
        """輸入斷面分組時不立即切換，僅亮起「✓ 套用」按鈕待使用者確認執行，避免打錯造成反覆重繪。"""
        if self._loading_form or self._syncing_fields or self._group_edit is None:
            return
        raw = self._group_edit.text().strip()
        pending = raw != self._applied_section_group
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(pending)
            if pending:
                self._apply_group_btn.setStyleSheet(
                    'QPushButton{background:#00549e; color:#ffffff; font-weight:bold; border-radius:4px; padding:3px 8px;}'
                    'QPushButton:hover{background:#003f7a;}'
                )
            else:
                self._apply_group_btn.setStyleSheet('')
        if self._rule_hint_lbl is not None:
            if pending:
                if not raw:
                    self._rule_hint_lbl.setText('⏳ 已清空分組，請按「✓ 套用」（或 Enter）確認切回單一斷面')
                elif parse_section_group(raw):
                    self._rule_hint_lbl.setText(f'⏳ 已輸入分組「{raw}」，請按「✓ 套用」（或 Enter）確認執行')
                else:
                    self._rule_hint_lbl.setText('⏳ 輸入分組中… 請以「+」分隔各段主梁數（例：2+3、3+2、0+3），完成後按「✓ 套用」')
            else:
                self._refresh_section_view()

    def _apply_section_group(self) -> bool:
        """確認執行斷面分組輸入（空白＝還原單一斷面；如 2+3＝啟動多段擴建編輯）。回傳是否套用成功。"""
        if self._group_edit is None:
            return True
        raw = self._group_edit.text().strip()
        counts = parse_section_group(raw)
        if raw and len(counts) < 2:
            QMessageBox.information(
                self, '斷面分組格式提示',
                '請以「+」分隔至少兩段主梁數量（例：2+3、3+2、0+3、1+3+1，0 代表實心板擴建段），\n'
                '或清空內容後按「✓ 套用」切回單一斷面。',
            )
            self._group_edit.setFocus()
            return False
        norm = '+'.join(str(c) for c in counts) if len(counts) >= 2 else ''
        self._applied_section_group = norm
        if self._group_edit.text().strip() != norm:
            self._set_text_of_key('section_group', norm)
        if not norm:
            self._set_text_of_key('widened_section', '')
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(False)
            self._apply_group_btn.setStyleSheet('')
        self.form_host.setUpdatesEnabled(False)
        try:
            self._sync_widened_editor_from_fields(rebuild=True)
            self._refresh_section_view()
        finally:
            self.form_host.setUpdatesEnabled(True)
        self._set_dirty(bool(self._collect_edits()))
        return True

    def _sync_widened_editor_from_fields(self, *, rebuild: bool = False):
        if self._widened_editor is None:
            return
        counts = parse_section_group(self._applied_section_group)
        full_w = (
            to_float(self._text_of_key('full_width'))
            or to_float(self._text_of_key('width_min'))
            or to_float(self._text_of_key('width_max'))
            or 0.0
        )
        span_m = max_span_from_text(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
        )
        if len(counts) < 2:
            self._widened_editor.hide()
            return
        existing = parse_widened_spec(self._text_of_key('widened_section'))
        need_new = existing is None or len(existing.get('segments') or []) != len(counts)
        if not need_new:
            # 檢查每段梁數是否與分組字串一致
            ex_counts = [int(round(to_float(s.get('girder_count')) or 0)) for s in existing['segments']]
            if ex_counts != counts:
                need_new = True
        if need_new:
            spec = build_default_widened_spec(counts, full_w, self._current_form_values())
            self._set_text_of_key('widened_section', format_widened_spec(spec))
            self._widened_editor.set_spec(spec, full_width=full_w, span_m=span_m)
        elif rebuild or not self._widened_editor.isVisible():
            self._widened_editor.set_spec(existing, full_width=full_w, span_m=span_m)
        else:
            self._widened_editor.set_context(full_width=full_w, span_m=span_m)
        self._widened_editor.show()

    def _on_widened_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('widened_section', format_widened_spec(spec))
        # 若使用者於分頁修改了段內主梁數，同步更新斷面分組字串
        counts = [int(round(to_float(s.get('girder_count')) or 0)) for s in (spec.get('segments') or [])]
        if len(counts) >= 2:
            grp_txt = '+'.join(str(c) for c in counts)
            self._applied_section_group = grp_txt
            if self._text_of_key('section_group') != grp_txt:
                self._set_text_of_key('section_group', grp_txt)
            if self._apply_group_btn is not None:
                self._apply_group_btn.setEnabled(False)
                self._apply_group_btn.setStyleSheet('')
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _apply_solid_slab_rule(self, *, mark_dirty: bool = True) -> bool:
        """規則 1：主梁型式為實心板梁 → 主梁數量填 0、大梁高度填 0。"""
        gt = self._text_of_key('girder_type')
        if not is_solid_slab(gt):
            return False
        changed = False
        for k in ('girder_count', 'girder_height'):
            if k in self._by_key and self._text_of_key(k) != '0':
                self._set_text_of_key(k, '0')
                changed = True
        return changed and mark_dirty

    def _apply_pci_from_height(self, *, force: bool = False):
        """規則 2：I 型梁＋預力混凝土，輸入大梁高度後依跨徑自動判讀表 4 尺寸並填入預力I梁尺寸資料與大梁寬度。"""
        gt = self._text_of_key('girder_type')
        gm = self._text_of_key('girder_material')
        kind = classify_section_kind(gt, gm, structure_type=self._text_of_key('structure_type'))
        if kind != KIND_PCI and not force:
            return
        gh = to_float(self._text_of_key('girder_height'))
        if (gh is None or gh <= 0) and not force:
            return
        span_m = max_span_from_text(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
        )
        preferred = self._pci_type_box.currentData() if self._pci_type_box is not None else ''
        spacing = to_float(self._text_of_key('girder_spacing'))
        spec = build_pci_spec(
            span_m,
            gh if (gh and gh > 0) else None,
            preferred_type=str(preferred or '') or None,
            spacing_cm=spacing * 100.0 if spacing else None,
        )
        if (gh is None or gh <= 0) and force:
            self._set_text_of_key('girder_height', fmt_num(float(spec['GHT']) / 100.0, 2))
        self._set_text_of_key('pci_dimensions', format_pci_dimensions(spec))
        self._set_text_of_key('girder_width', fmt_num(float(spec['GTF']) / 100.0, 2))
        # 同步更新梁與梁間距與梁間板寬（只要已填懸臂板寬，即依最新全寬／梁寬／懸臂即時重算）
        if to_float(self._text_of_key('cantilever_width')) is not None:
            self._sync_from_cantilever()
        else:
            gw = to_float(self._text_of_key('girder_width'))
            iw = to_float(self._text_of_key('inner_slab_width'))
            if gw and iw:
                self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _sync_from_cantilever(self):
        """輸入懸臂板寬後，依剩餘長度配合主梁數量自動換算梁與梁間距與梁與梁間板寬。"""
        cant = to_float(self._text_of_key('cantilever_width'))
        if cant is None or cant < 0:
            return
        full_w = (
            to_float(self._text_of_key('full_width'))
            or to_float(self._text_of_key('width_min'))
            or to_float(self._text_of_key('width_max'))
            or 0.0
        )
        cnt_f = to_float(self._text_of_key('girder_count')) or 0.0
        g_cnt = int(round(cnt_f))
        gw = to_float(self._text_of_key('girder_width')) or 0.0
        res = spacing_from_cantilever(full_w, g_cnt, gw, cant)
        if res is None:
            return
        spacing, inner_w = res
        self._set_text_of_key('inner_slab_width', fmt_num(inner_w, 3))
        self._set_text_of_key('girder_spacing', fmt_num(spacing, 3))

    def _sync_spacing_and_slab(self, changed_key: str):
        """梁與梁間距（中心距）與梁與梁間板寬雙向連動：間距 ＝ 大梁寬度 ＋ 梁與梁間板寬。"""
        gw = to_float(self._text_of_key('girder_width'))
        if gw is None or gw <= 0:
            return
        if changed_key == 'girder_spacing':
            sp = to_float(self._text_of_key('girder_spacing'))
            if sp is not None and sp >= gw:
                self._set_text_of_key('inner_slab_width', fmt_num(sp - gw, 3))
        elif changed_key in ('inner_slab_width', 'girder_width'):
            iw = to_float(self._text_of_key('inner_slab_width'))
            if iw is not None and iw >= 0:
                self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))

    def _auto_distribute_width(self):
        """依全寬、主梁數量與大梁寬度自動分配懸臂板寬與梁與梁間板寬（不超出全寬）。"""
        full_w = to_float(self._text_of_key('full_width')) or 0.0
        cnt_f = to_float(self._text_of_key('girder_count')) or 0.0
        g_cnt = int(round(cnt_f))
        gw = to_float(self._text_of_key('girder_width')) or 0.0
        if full_w <= 0 or g_cnt <= 0 or gw <= 0:
            QMessageBox.information(self, '自動分配寬度', '請先確認「全寬」、「主梁數量」與「大梁寬度(m)」皆大於 0。')
            return
        cant = to_float(self._text_of_key('cantilever_width'))
        inner = to_float(self._text_of_key('inner_slab_width'))
        # 若目前已超出全寬，不鎖定任一側直接重算合適比例
        if self._section_model.exceeds_full_width:
            cant, inner = None, None
        res = auto_distribute_widths(full_w, g_cnt, gw, cantilever_width=cant, inner_slab_width=inner)
        if res is None:
            QMessageBox.warning(
                self, '自動分配寬度',
                f'{g_cnt} 支大梁總寬 ({g_cnt * gw:.2f} m) 已超過全寬 ({full_w:.2f} m)，請先調整主梁數量或大梁寬度。',
            )
            return
        new_c, new_s = res
        self._set_text_of_key('cantilever_width', fmt_num(new_c, 3))
        self._set_text_of_key('inner_slab_width', fmt_num(new_s, 3))
        self._set_text_of_key('girder_spacing', fmt_num(gw + new_s, 3))
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _refresh_section_view(self):
        vals = self._current_form_values()
        model = compute_section_model(vals)
        self._section_model = model
        bname = self._current_bridge.name if self._current_bridge else ''
        self.section_diagram.set_model(model, bname)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_model(model, bname)
        self.section_diagram.set_crossover(str(vals.get('crossover') or ''))

        # 依橋型與擴建模式動態隱藏不相關欄位並重新緊密排列網格（不留空白格）
        self._apply_section_field_visibility(model)
        self._sync_railing_editor(model)

        if self._widened_hint_lbl is not None:
            if self._widened_hints and not model.is_widened:
                hint_src = '、'.join(self._widened_hints)
                self._widened_hint_lbl.setText(
                    f'💡 檢測紀錄提及擴建／拓寬（{hint_src}）：若為併聯擴建橋，可於下方「斷面分組」輸入分組（例：2+3）'
                )
                self._widened_hint_lbl.show()
            else:
                self._widened_hint_lbl.hide()

        if self._widened_editor is not None and model.is_widened:
            self._widened_editor.set_context(full_width=model.full_width, span_m=model.span_m)
            self._widened_editor.update_overflow_states(
                [s.exceeds_segment_width for s in model.segments],
                model.exceeds_full_width,
            )

        if self._rule_hint_lbl is not None:
            if model.is_widened:
                extra = f'（{model.info_notes[0]}）' if model.info_notes else ''
                self._rule_hint_lbl.setText(
                    f'📌 擴建分段模式（{model.section_group}，共 {len(model.segments)} 段）：各段可獨立選橋型、左右懸臂與主梁起始點{extra}'
                )
            elif model.is_culvert:
                self._rule_hint_lbl.setText('📌 箱涵構造：請確認頂板厚、底板厚、端牆厚（多孔另填中隔板厚）；空白時底板同頂板、牆厚以 0.35 m 繪製；'
                                            '上、下斜板寬高請手動輸入')
            elif model.kind == KIND_SOLID_SLAB:
                self._rule_hint_lbl.setText('📌 實心板梁：主梁數量與大梁高度自動設為 0，僅需確認橋面板厚')
            elif model.kind == KIND_PCI:
                span_s = f'（代表跨徑 {fmt_num(model.span_m, 1)} m）' if model.span_m else ''
                self._rule_hint_lbl.setText(f'📌 預力混凝土 I 型梁{span_s}：輸入「大梁高」即自動依跨徑套用表 4 尺寸')
            elif model.kind == KIND_T_GIRDER:
                self._rule_hint_lbl.setText('📌 T 型梁：請輸入大梁高／寬、梁間距／板寬、懸臂板寬與 45° 斜板高')
            elif model.kind == KIND_STEEL_I:
                self._rule_hint_lbl.setText('📌 鋼結構 I 型梁：請手動輸入大梁高／寬、梁間距／板寬與懸臂板寬')
            else:
                self._rule_hint_lbl.setText('📌 提示：I型梁請於「主梁材質」填入「預力混凝土」或「鋼結構」以啟用對應規則')

        # 超出全寬時將寬度相關欄位標紅框警示
        warn_style = 'border:1.5px solid #dc2626; background:#fff5f5;' if (model.exceeds_full_width and not model.is_widened) else ''
        for wk in ('girder_width', 'girder_spacing', 'cantilever_width', 'inner_slab_width'):
            w = self._by_key.get(wk)
            if isinstance(w, QLineEdit):
                w.setStyleSheet(warn_style)

        # 同步更新橋面板平面圖（橫隔梁）與橋墩立面圖（防落設施）
        self._refresh_plan_and_pier_views(sync_editors=True)

    def _other_railings(self) -> list[tuple[str, str]]:
        """同工作表其他橋存過的護欄細部。"""
        cur = self._current_bridge
        return [(b.name, str(b.values['railing_detail'])) for b in self._bridges
                if cur is not None and b.sheet == cur.sheet and b.key != cur.key and str(b.values.get('railing_detail') or '').strip()]

    def _on_railing_detail_changed(self, text: str):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('railing_detail', text)
        self._refresh_section_view()
        if self._diagram_visible:
            self._show_diagram_tab(TAB_SIDE)
        self._set_dirty(bool(self._collect_edits()))

    def _sync_railing_editor(self, model: SectionModel):
        if self._rail_editor is None:
            return
        self._group_boxes[_RAIL_GROUP].setVisible(model.railing_type == RAILING_OPEN_OLD)
        self._rail_editor.set_text(self._text_of_key('railing_detail'))
        spans = parse_span_distribution(self._text_of_key('distribution')) or [model.span_m or 0.0]
        self._rail_editor.set_context(model.railing_height, model.railing_width,
                                      [(i, float(x)) for i, x in enumerate(spans, 1) if float(x or 0.0) > 0])

    def _site_pier_context(self) -> tuple[str, float | None, bool]:
        """從已建檔基本資料／梁下淨高／最新檢測紀錄讀取橋墩型式、代表淨高與防落線索。"""
        site_pier = ''
        has_af_hint = False
        data = self._current_data
        if data is not None:
            bvals = (data.basic or {}).get('values') or {}
            cad = bvals.get('cad') or {}
            sf = bvals.get('site_fields') or {}
            site_pier = str(cad.get('橋墩型式') or sf.get('橋墩型式') or '').strip()
            self._site_abut_type = str(cad.get('橋台型式') or sf.get('橋台型式') or '').strip()
            rows = (data.latest or {}).get('rows') or []
            has_af_hint = any('防落' in str(r.get('component') or '') for r in rows if isinstance(r, dict))
        else:
            self._site_abut_type = ''
        clr = parse_clearance_m(self._text_of_key('height_now')) or parse_clearance_m(self._text_of_key('height_prior'))
        return site_pier, clr, has_af_hint

    def _refresh_plan_and_pier_views(self, *, sync_editors: bool = False):
        model = self._section_model
        span_count, span_lengths = _parse_span_lengths(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
            self._current_data,
        )
        si = max(1, min(span_count, self.section_diagram.current_span_index()))
        span_len_cur = span_lengths[si - 1] if span_lengths else (model.span_m or 15.0)
        site_pier, clr_m, has_af_hint = self._site_pier_context()

        # 1. 橋台（兩端同型式）：先算，供橋墩帽梁短邊投影預設與跨長內背牆扣除
        ad_raw = self._text_of_key('abutment_data')
        site_abut = getattr(self, '_site_abut_type', '')
        if sync_editors and self._abut_editor is not None:
            self._abut_editor.set_context_and_spec(
                model, ad_raw, site_abut_type=site_abut, clearance_m=clr_m, has_anti_fall_hint=has_af_hint,
            )
        abut_model = compute_abutment_model(
            model, ad_raw, site_abut_type=site_abut, clearance_m=clr_m, has_anti_fall_hint=has_af_hint,
        )

        # 2. 橋墩（多跨）：帽梁短邊投影長預設＝橋台 B2（B2+B3）× 2
        has_pier = span_count >= 2
        if self._pier_group_box is not None:
            self._pier_group_box.setVisible(has_pier)
        self.section_diagram.set_pier_tab_visible(has_pier)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_pier_tab_visible(has_pier)
        pd_raw = self._text_of_key('pier_data')
        pier_model = None
        if has_pier:
            if sync_editors and self._pier_editor is not None:
                self._pier_editor.set_context_and_spec(
                    model, pd_raw,
                    site_pier_type=site_pier,
                    clearance_m=clr_m,
                    has_anti_fall_hint=has_af_hint,
                    span_count=span_count,
                    abut_seat_m=abut_model.seat_w,
                )
            pier_model = compute_pier_model(
                model,
                pd_raw,
                site_pier_type=site_pier,
                clearance_m=clr_m,
                has_anti_fall_hint=has_af_hint,
                span_count=span_count,
                abut_seat_m=abut_model.seat_w,
            )

        # 3. 橋面板平面（跨長含背牆；橋墩端計入短邊投影長一半）
        dd_raw = self._text_of_key('diaphragm_data')
        if sync_editors and self._diaphragm_editor is not None:
            self._diaphragm_editor.set_context_and_spec(model, dd_raw, span_length_m=span_len_cur)
        plan_model = compute_deck_plan_model(
            model,
            dd_raw,
            span_index=si,
            span_count=span_count,
            span_lengths=span_lengths,
            pci_flange=self.section_diagram.plan_pci_flange(),
            **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
        )
        view_plans = {si: plan_model}

        def view_plan_of(s_no: int):          # 全橋下構平面圖：各跨與目前圖面相同的仰視翼緣寬
            if s_no not in view_plans:
                view_plans[s_no] = compute_deck_plan_model(
                    model, dd_raw, span_index=s_no, span_count=span_count, span_lengths=span_lengths, pci_flange=self.section_diagram.plan_pci_flange(),
                    **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
                )
            return view_plans[s_no]

        self.section_diagram.set_plan_model(plan_model, span_lengths, plan_of=view_plan_of)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_plan_model(plan_model)
        # A1／A2 端橫斷面：頭尾橫隔梁編號取第 1 跨頭端／末跨尾端
        end_plans = {si: plan_model}

        def plan_of(s_no: int):
            if s_no not in end_plans:
                end_plans[s_no] = compute_deck_plan_model(
                    model, dd_raw, span_index=s_no, span_count=span_count, span_lengths=span_lengths,
                    **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
                )
            return end_plans[s_no]

        self.section_diagram.set_abut_end_plans(plan_of(1), plan_of(max(1, span_count)))
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abut_end_plans(plan_of(1), plan_of(max(1, span_count)))
            self.basic_preview.set_span_plans(plan_of, [
                float(span_lengths[i] if i < len(span_lengths or ()) else plan_model.span_length_m) for i in range(max(1, span_count))])

        if pier_model is not None:
            self.section_diagram.set_pier_model(model, pier_model, plan_of=plan_of)
            if hasattr(self, 'basic_preview'):
                self.basic_preview.set_pier_model(model, pier_model)
            p_box = self._group_boxes.get('橋墩與防落設施設計（下構立面圖）')
            if p_box is not None:
                af_txt = '含防落' if pier_model.has_anti_fall else '無防落'
                p_box.set_summary(f'{pier_model.pier_type}　｜　{af_txt}　｜　墩高 {fmt_num(pier_model.pier_height_m, 2)}m')

        # 4. 橋台圖：防落位置用橋台自己的設定；尚未自訂者沿用橋墩（梁間／懸臂端）
        if self._abut_editor is not None:
            self._abut_editor.set_pier_af(pd_raw, has_pier)
        af_blocks, af_h = abutment_anti_fall(model, abut_model, pd_raw, clearance_m=clr_m, span_count=span_count)
        self.section_diagram.set_abutment_model(model, abut_model, af_blocks=af_blocks, af_height_m=af_h)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abutment_model(model, abut_model, af_blocks=af_blocks, af_height_m=af_h)
        a_box = self._group_boxes.get(_ABUT_GROUP)
        if a_box is not None:
            af_txt = '含防落' if abut_model.has_anti_fall else '無防落'
            a_box.set_summary(f'{abut_model.abut_type}　｜　{abut_model.seat_label} '
                              f'{fmt_num(abut_model.seat_w * 100, 1)}cm　｜　{af_txt}')
        d_box = self._group_boxes.get(_DIAPHRAGM_GROUP)
        if d_box is not None:
            d_cnt = len(plan_model.diaphragms)
            d_box.set_summary(f'{plan_model.bridge_kind_label}　｜　{d_cnt} 道橫隔梁' if d_cnt else f'{plan_model.bridge_kind_label}　｜　無橫隔梁')

    def _on_diaphragm_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('diaphragm_data', format_diaphragm_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            self._show_diagram_tab(TAB_PLAN)
        self._set_dirty(bool(self._collect_edits()))

    def _on_pier_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('pier_data', format_pier_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            bp = getattr(self, 'basic_preview', None)
            if not (self._workspace_mode == 'basic' and bp is not None and bp.tabs.currentIndex() == bp.TAB_PIER_SIDE):
                self._show_diagram_tab(TAB_PIER)       # 正在看橋墩側視圖時留在原分頁，直接看尺寸變化
        self._set_dirty(bool(self._collect_edits()))

    def _on_abut_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('abutment_data', format_abutment_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            bp = getattr(self, 'basic_preview', None)
            if not (self._workspace_mode == 'basic' and bp is not None and bp.tabs.currentIndex() == bp.TAB_ABUT_SIDE):
                self._show_diagram_tab(TAB_ABUT)       # 正在看橋台側視圖時留在原分頁，直接看尺寸變化
        self._set_dirty(bool(self._collect_edits()))

    def _open_abut_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_ABUT)

    def _open_plan_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_PLAN)

    def _open_pier_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_PIER)

    def _apply_culvert_visibility(self, is_culv: bool):
        """箱涵沒有主梁、橫隔梁與橋台：隱藏主梁型式／材質、橫隔梁配置、橋台設計與橋台立面圖分頁（只隱藏，不清除資料）。"""
        # 只靠「主梁型式」填箱涵時保留該欄，否則無從改回其他橋型
        gt_decides = bool(self._text_of_key('girder_type')) and not is_box_culvert(self._text_of_key('structure_type'))
        regrid = []
        for key, show in (('girder_type', not is_culv or gt_decides), ('girder_material', not is_culv)):
            grid, lbl, ed = self._medium_pairs.get(key, (None, None, None))
            if grid is not None and ed.isHidden() == show:
                lbl.setVisible(show)
                ed.setVisible(show)
                regrid.append(grid)
        for entry in self._resp_grids:
            if any(entry['grid'] is g for g in regrid):
                self._layout_resp_grid(entry, entry['cols'])
        for title in (_DIAPHRAGM_GROUP, _ABUT_GROUP):
            box = self._group_boxes.get(title)
            if box is not None:
                box.setVisible(not is_culv)
        self.section_diagram.set_abut_tab_visible(not is_culv)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abut_tab_visible(not is_culv)

    def _apply_section_field_visibility(self, model: SectionModel):
        """依橋型與是否為擴建分段，隱藏不相關斷面欄位並即時重排 3 欄網格：
        - 擴建分段模式：隱藏單一斷面的大梁細部輸入，交由分段編輯區逐段設定
        - 實心板梁：除橋面板厚外，其餘大梁欄位與自動分配按鈕全部隱藏
        - T 型梁：隱藏預力I梁尺寸資料與 PCI 工具列
        - 預力 I 型梁：隱藏 T 梁斜板高
        - 鋼結構 I 型梁：隱藏 T 梁斜板高與預力I梁尺寸資料
        """
        from ..core.section import KIND_BOX_CULVERT
        is_culv = model.kind == KIND_BOX_CULVERT
        hidden = hidden_section_fields(model.kind, model.girder_type)
        if model.railing_type != RAILING_BLOCK_SPACED:
            hidden = set(hidden) | {'railing_spacing'}
        if is_culv and int(getattr(model, 'culvert_spans', 1) or 1) < 2:
            hidden = set(hidden) | {'midwall_thickness'}
        # 箱涵構造：將「面板厚(m)」動態改標為「頂板厚(m)」
        if self._section_short_pairs:
            for k_, lbl_, _ed in self._section_short_pairs:
                if k_ == 'deck':
                    lbl_.setText('頂板厚(m)' if is_culv else '面板厚(m)')
                    break
        self._apply_culvert_visibility(is_culv)
        if model.is_widened:
            hidden = set(hidden) | {
                'girder_height', 'girder_width', 'girder_spacing',
                'cantilever_width', 'inner_slab_width', 't_haunch_height', 'pci_dimensions',
            }

        if self._auto_w_btn is not None:
            self._auto_w_btn.setVisible(not model.is_widened and model.kind not in (KIND_SOLID_SLAB, KIND_BOX_CULVERT))

        show_single_origin = not model.is_widened and model.kind not in (KIND_SOLID_SLAB, KIND_BOX_CULVERT)
        if self._single_origin_lbl is not None:
            self._single_origin_lbl.setVisible(show_single_origin)
        if self._single_origin_box is not None:
            self._single_origin_box.setVisible(show_single_origin)

        if self._pci_row_widget is not None:
            show_pci = (not model.is_widened) and (
                model.kind == KIND_PCI or (
                    'I' in model.girder_type.upper()
                    and model.kind not in (KIND_STEEL_I, KIND_SOLID_SLAB, KIND_T_GIRDER)
                )
            )
            self._pci_row_widget.setVisible(show_pci)

        if self._widened_editor is not None:
            self._widened_editor.setVisible(model.is_widened)

        if self._section_short_grid is not None and self._section_short_pairs:
            vis_keys = tuple(key for key, _lbl, _ed in self._section_short_pairs if key not in hidden)
            if vis_keys != self._last_visible_short_keys:
                self._last_visible_short_keys = vis_keys
                was_up = self.form_host.updatesEnabled()
                if was_up:
                    self.form_host.setUpdatesEnabled(False)
                try:
                    for key, lbl, ed in self._section_short_pairs:
                        show = key not in hidden
                        lbl.setVisible(show)
                        ed.setVisible(show)
                    for entry in self._resp_grids:
                        if entry['grid'] is self._section_short_grid:
                            self._layout_resp_grid(entry, entry['cols'])
                finally:
                    if was_up:
                        self.form_host.setUpdatesEnabled(True)

        for key, lbl, ed in self._section_multi_pairs:
            show = key not in hidden
            if (not lbl.isHidden()) != show:
                lbl.setVisible(show)
            if (not ed.isHidden()) != show:
                ed.setVisible(show)
