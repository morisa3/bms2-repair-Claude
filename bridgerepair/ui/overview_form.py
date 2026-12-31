"""基本資料表單：依分組建立欄位、收集修改與還原。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QToolButton, QWidget,
)

from ..core.section import (
    classify_section_kind, DEFAULT_RAILING_SPACING, KIND_PCI, normalize_railing_type, PCI_TYPE_ORDER,
    RAILING_BLOCK_SPACED, RAILING_TYPES,
)
from ..core.girder_specs import fmt_num
from ..core.widened_spec import ORIGIN_LEFT, ORIGIN_RIGHT, to_float
from ..core.summary import detect_widened_hints
from bridgefill.ui import theme
from .abutment_editor import AbutmentEditor
from .basic_preview import BasicPreviewWidget
from .diaphragm_editor import DiaphragmEditor
from .form_widgets import _AutoHeightPlainTextEdit, _CollapsibleGroupBox, _field_label
from .pier_editor import PierEditor
from .railing_editor import RailingEditor
from .diagram_tabs import TAB_ABUT, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE
from .wheel_guard import install_wheel_guard, WheelSafeCombo
from .widened_editor import WidenedSectionEditor

# 多行輸入欄位
MULTILINE_KEYS = {
    'section', 'pci_dimensions',
    'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired',
}
# 梁下淨高欄位（置於前後期劣化群組內，並排 2 欄且依文字行數自動調高：單跨 1 行緊湊顯示、多跨自動展開）
COMPACT_MULTILINE_KEYS = {'height_prior', 'height_now'}
# 單一數字／短代碼欄位（縮減寬度、每列並排 3 欄）
SHORT_NUMERIC_KEYS = {
    'serial', 'spans', 'length', 'width_min', 'width_max', 'full_width',
    'girder_count', 'railing', 'railing_spacing', 'deck', 'bottom_slab',
    'headwall_thickness', 'midwall_thickness', 'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
    'girder_height', 'girder_width',
    'girder_spacing', 'cantilever_width', 'inner_slab_width', 't_haunch_height',
}
# 分組順序定義
FIELD_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('基本識別與定位', (
        'serial', 'id', 'code', 'township', 'name', 'grade', 'route',
        'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc', 'lon', 'lat',
    )),
    ('斷面尺寸與橫斷面估算（即時繪圖）', (
        'spans', 'length', 'full_width',
        'width_min', 'width_max', 'girder_count',
        'railing', 'railing_spacing', 'deck', 'bottom_slab', 'headwall_thickness', 'midwall_thickness',
        'culvert_haunch_width', 'culvert_haunch_height',
        'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height', 'girder_height',
        'girder_width', 'girder_spacing', 'cantilever_width',
        'inner_slab_width', 't_haunch_height',
        'distribution', 'structure_type', 'girder_type', 'girder_material', 'railing_type',
        'pci_dimensions', 'section',
    )),
    ('前後期劣化、梁下淨高與維修紀錄', (
        'latest_date', 'prior_date',
        'height_prior', 'height_now',
        'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired',
    )),
)
# 緊湊顯示用短標籤
SHORT_LABELS: dict[str, str] = {
    'serial': '序號',
    'id': '系統ID',
    'code': '橋梁編號',
    'township': '鄉鎮',
    'name': '橋梁名稱',
    'lon': 'GPS經度',
    'lat': 'GPS緯度',
    'grade': '道路等級',
    'route': '路線',
    'spans': '跨數',
    'length': '橋長(m)',
    'distribution': '跨數分配',
    'width_min': '最小淨寬',
    'width_max': '最大淨寬',
    'full_width': '全寬(m)',
    'crossover': '跨越物體',
    'landmark': '參考地標',
    'corrosion_steel': '腐蝕等級(碳鋼)',
    'corrosion_zinc': '腐蝕等級(鋅)',
    'structure_type': '結構型式',
    'girder_type': '主梁型式',
    'girder_material': '主梁材質',
    'girder_count': '主梁數量',
    'section_group': '斷面分組',
    'railing_type': '欄杆型式',
    'railing': '欄杆高(m)',
    'railing_spacing': '護欄間隔(m)',
    'deck': '面板厚(m)',
    'bottom_slab': '底板厚(m)',
    'headwall_thickness': '端牆厚(m)',
    'midwall_thickness': '中隔板厚(m)',
    'culvert_haunch_width': '上斜板寬(m)',
    'culvert_haunch_height': '上斜板高(m)',
    'culvert_haunch_bottom_width': '下斜板寬(m)',
    'culvert_haunch_bottom_height': '下斜板高(m)',
    'girder_height': '大梁高(m)',
    'girder_width': '大梁寬(m)',
    'girder_spacing': '梁間距(m)',
    'cantilever_width': '懸臂板寬(m)',
    'inner_slab_width': '梁間板寬(m)',
    't_haunch_height': 'T梁斜板高(m)',
    'pci_dimensions': '預力I梁尺寸資料',
    'widened_section': '擴建斷面資料',
    'height_prior': '前期梁下淨高(m)',
    'height_now': '本期梁下淨高(m)',
}
# 箱涵連接角斜板：只能手動輸入
_HAUNCH_FIELDS: tuple[str, ...] = (
    'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
)
# 舊總表沒有這些欄時仍顯示（值取自建檔 JSON／cad.json）；使用者改過才於總表補欄
_CULVERT_FIELDS: tuple[str, ...] = (
    'bottom_slab', 'headwall_thickness', 'midwall_thickness', *_HAUNCH_FIELDS,
)
_DIAPHRAGM_GROUP = '橫隔梁配置（橋面板平面圖・圖 3.2-2 編碼）'
_ABUT_GROUP = '橋台設計（橋台立面圖）'
_RAIL_GROUP = '舊式穿透式護欄細部（側視圖）'


class OverviewFormMixin:
    """基本資料表單的建立與存取。"""

    def _reset_form_state(self, data):
        """清空所有欄位編輯器索引與專屬編輯區參照，並偵測擴建提示。"""
        self._loading_form = True
        self._forget_editors()
        self._group_boxes.clear()
        self._widened_hints = detect_widened_hints(
            data.latest if data else None,
            data.prior if data else None,
            data.basic if data else None,
        )

    def _add_field_groups(self, _val_of, by_key, headers, placed_cols):
        """依 FIELD_GROUPS 建立各欄位群組（斷面群組附橫隔梁／橋墩／橋台編輯區），其餘欄位歸入「其他總表欄位」。"""
        special_section_cols = {}
        for sk in ('section_group', 'widened_section', 'railing_detail', 'diaphragm_data', 'pier_data', 'abutment_data'):
            if sk in by_key:
                scol, slbl = by_key[sk]
                special_section_cols[sk] = (scol, slbl)
                placed_cols.add(scol)

        for group_title, keys in FIELD_GROUPS:
            items: list[tuple[int, str, str]] = []
            for k in keys:
                if k in by_key:
                    col, lbl = by_key[k]
                    items.append((col, k, SHORT_LABELS.get(k, lbl)))
                    placed_cols.add(col)
                elif k == 'girder_spacing' and ('girder_width' in by_key or 'inner_slab_width' in by_key):
                    # 若舊 Excel 尚未新增「梁與梁間距」欄，仍提供同步計算欄（寫入時自動換算回梁與梁間板寬）
                    items.append((0, 'girder_spacing', SHORT_LABELS['girder_spacing']))
                elif k == 'structure_type' and ('girder_type' in by_key or 'full_width' in by_key):
                    items.append((0, k, SHORT_LABELS[k]))
                elif k in _CULVERT_FIELDS and ('deck' in by_key or 'full_width' in by_key):
                    items.append((0, k, SHORT_LABELS[k]))      # 僅箱涵顯示（_apply_section_field_visibility）
                elif k == 'railing_type' and ('railing' in by_key or 'full_width' in by_key):
                    # 若舊 Excel 尚未新增「欄杆型式」欄，仍提供下拉選擇供即時斷面製圖與 cad.json 使用
                    items.append((0, 'railing_type', SHORT_LABELS['railing_type']))
                elif k == 'railing_spacing' and ('railing' in by_key or 'full_width' in by_key):
                    # 塊狀護欄(間隔式) 專屬間隔欄（預設 0.5m，僅選擇間隔式時顯示）
                    items.append((0, 'railing_spacing', SHORT_LABELS['railing_spacing']))
            if items:
                is_section_group = '斷面尺寸' in group_title
                self._add_group(
                    group_title, items, _val_of,
                    is_section_group=is_section_group,
                    special_section_cols=special_section_cols if is_section_group else None,
                )
                if is_section_group:
                    self._add_railing_group(_val_of, special_section_cols)
                    self._add_diaphragm_and_pier_groups(_val_of, special_section_cols)

        extras = [(col, k, lbl) for col, k, lbl in headers if col not in placed_cols]
        if extras:
            self._add_group('其他總表欄位', extras, _val_of, is_section_group=False)

    def _restore_cad_baseline(self, by_key, restored_from_cad):
        """若從 cad.json 還原了總表尚未保存的設計欄位，將原基準設回空值，方便一鍵 Ctrl+S 同步寫回 Excel。"""
        if restored_from_cad:
            for k in restored_from_cad:
                if k in self._virtual_originals:
                    self._virtual_originals[k] = ''
                elif k in by_key:
                    self._original_values[by_key[k][0]] = ''
            self.detail_meta.setText(self.detail_meta.text() + '　｜　已由 cad.json 還原擴建／斷面設定（按 Ctrl+S 可回存總表）')

    def _init_girder_spacing_display(self):
        """補算虛擬「梁與梁間距」初始顯示值（計入初始基準，避免一開啟就誤判未儲存）。"""
        if 'girder_spacing' in self._by_key and not self._text_of_key('girder_spacing'):
            gw = to_float(self._text_of_key('girder_width'))
            iw = to_float(self._text_of_key('inner_slab_width'))
            if gw is not None and iw is not None and (gw > 0 or iw > 0):
                init_sp = fmt_num(gw + iw, 3)
                self._set_text_of_key('girder_spacing', init_sp)
                if 'girder_spacing' in self._virtual_editors:
                    self._virtual_originals['girder_spacing'] = init_sp

    def _finalize_detail_form(self, data):
        """結束載入：同步擴建編輯器、實心板規則、更新斷面圖與標註、出圖排版脈絡與未儲存狀態。"""
        # 規則 1：實心板梁若總表尚未填主梁數量／大梁高度，自動補 0（方便使用者一鍵儲存回總表）
        self._loading_form = False
        self._sync_widened_editor_from_fields(rebuild=True)
        install_wheel_guard(self.form_host)
        auto_filled_solid = self._apply_solid_slab_rule(mark_dirty=True)
        self._refresh_section_view()
        self.section_diagram.set_annotations(
            data.annotations if data else [],
            latest_scan=data.latest if data else None,
            flow_direction=data.flow_direction if data else '',
            flow_direction_upper=getattr(data, 'flow_direction_upper', data.flow_direction if data else '') if data else '',
            flow_direction_lower=getattr(data, 'flow_direction_lower', data.flow_direction if data else '') if data else '',
            flow_offset_rel=data.flow_offset_rel if data else (0.0, 0.0),
            extension_lines=data.extension_lines if data else [],
            diagram_state=data.diagram_state if data else {},
        )
        self._sync_sheet_layout_context()
        self._set_dirty(auto_filled_solid or bool(self._collect_edits()))

    def _group_summary_text(self, title: str, items: list[tuple[int, str, str]], val_fn) -> str:
        vals = {k: str(val_fn(col, k) or '').strip() for col, k, _ in items}
        if '基本識別' in title:
            parts = [
                f'編號 {vals["code"]}' if vals.get('code') else '',
                vals.get('township', ''),
                vals.get('grade', ''),
                vals.get('route', ''),
            ]
            return '　｜　'.join(p for p in parts if p)
        if '斷面尺寸' in title:
            parts = [
                vals.get('girder_type', '') or vals.get('structure_type', ''),
                f'{vals["spans"]} 跨' if vals.get('spans') else '',
                f'全寬 {vals["full_width"]}m' if vals.get('full_width') else '',
                f'{vals["girder_count"]} 支梁' if vals.get('girder_count') else '',
            ]
            return '　｜　'.join(p for p in parts if p)
        if '前後期劣化' in title:
            parts = [
                f'最新 {vals["latest_date"]}' if vals.get('latest_date') else '',
                f'淨高 {vals["height_now"].splitlines()[0]}' if vals.get('height_now') else '',
            ]
            if vals.get('new3') and vals['new3'] != '無':
                parts.append('有本期 U≧3')
            elif vals.get('prior3') and vals['prior3'] != '無':
                parts.append('有前期 U≧3')
            return '　｜　'.join(p for p in parts if p)
        return ''

    def _on_group_collapse_toggled(self, title: str, collapsed: bool, *, diagram_tab: int | None = None):
        if collapsed:
            self._collapsed_groups.add(title)
        else:
            self._collapsed_groups.discard(title)
            if '斷面尺寸' in title:
                self._refresh_section_view()
            if diagram_tab is not None and self._diagram_visible:
                self._show_diagram_tab(diagram_tab)

    def _show_diagram_tab(self, tab: int):
        """切換右側圖面分頁（tab 為繪圖工作的分頁編號）：基本資料頁換成即時幾何預覽的對應分頁。"""
        if self._workspace_mode == 'basic' and hasattr(self, 'basic_preview'):
            bp = BasicPreviewWidget
            basic_tab = {TAB_SECTION: bp.TAB_SECTION, TAB_PLAN: bp.TAB_PLAN, TAB_PIER: bp.TAB_PIER, TAB_ABUT: bp.TAB_ABUT, TAB_SIDE: bp.TAB_RAIL}.get(tab)
            if basic_tab is not None:
                self.basic_preview.show_tab(basic_tab)
        else:
            self.section_diagram.show_tab(tab)

    def _add_group(
        self, title: str, items: list[tuple[int, str, str]], val_fn, *,
        is_section_group: bool, special_section_cols: dict | None = None,
    ):
        summary = self._group_summary_text(title, items, val_fn)
        start_collapsed = title in self._collapsed_groups
        box = _CollapsibleGroupBox(title, self.form_host, collapsed=start_collapsed, summary=summary)
        self._group_boxes[title] = box
        tab_hint = TAB_SECTION if is_section_group else None
        box.toggled_collapse.connect(
            lambda c, t=title, dt=tab_hint: self._on_group_collapse_toggled(t, c, diagram_tab=dt)
        )
        outer = box.body_layout()

        if is_section_group:
            self._build_section_group_controls(outer, val_fn, special_section_cols)

        # 四類排版：1) 3欄緊湊短數字  2) 2欄中等文字／下拉  3) 2欄精簡自動高度（梁下淨高）  4) 全寬自動高度多行文字
        short_items = [it for it in items if it[1] in SHORT_NUMERIC_KEYS]
        med_items = [
            it for it in items
            if it[1] not in SHORT_NUMERIC_KEYS and it[1] not in MULTILINE_KEYS and it[1] not in COMPACT_MULTILINE_KEYS
        ]
        compact_multi_items = [it for it in items if it[1] in COMPACT_MULTILINE_KEYS]
        multi_items = [it for it in items if it[1] in MULTILINE_KEYS]

        if short_items:
            self._add_short_fields(outer, short_items, val_fn, is_section_group)

        if is_section_group:
            # 擴建／分組斷面專屬分段編輯區（僅在斷面分組含 '+' 時顯示）
            self._widened_editor = WidenedSectionEditor()
            self._widened_editor.spec_changed.connect(self._on_widened_spec_changed)
            self._widened_editor.hide()
            outer.addWidget(self._widened_editor)

        if med_items:
            self._add_medium_fields(outer, med_items, val_fn)

        if compact_multi_items:
            self._add_compact_multiline_fields(outer, compact_multi_items, val_fn)

        if multi_items:
            self._add_multiline_fields(outer, multi_items, val_fn, is_section_group)

        if is_section_group and self._widened_store_edit is not None:
            box.mark_always_hidden(self._widened_store_edit)
        box.apply_initial_collapse()
        self.form_layout.addWidget(box)

    def _build_section_group_controls(self, outer, val_fn, special_section_cols: dict | None):
        """斷面群組專屬控制：擴建線索提醒、規則提示與快捷鈕、斷面分組／主梁起算列、隱藏的擴建斷面儲存框、PCI 套用列。"""
        # 擴建線索提醒條（僅在檢測紀錄提及擴建／拓寬且尚未填分組時顯示）
        self._widened_hint_lbl = QLabel('')
        self._widened_hint_lbl.setWordWrap(True)
        self._widened_hint_lbl.setStyleSheet(
            'background:#fffbeb; color:#92400e; border:1px solid #f59e0b; border-radius:4px; padding:4px 6px; font-size:9pt;'
        )
        self._widened_hint_lbl.hide()
        outer.addWidget(self._widened_hint_lbl)

        # 斷面規則提示＋快捷按鈕列（依全寬自動分配）
        helper = QWidget()
        hl = QHBoxLayout(helper)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(5)
        self._rule_hint_lbl = QLabel('')
        self._rule_hint_lbl.setWordWrap(True)
        self._rule_hint_lbl.setStyleSheet('color:#0f2c4c; font-size:9pt;')
        self._auto_w_btn = QPushButton('⚡ 依全寬自動分配')
        self._auto_w_btn.setToolTip('依全寬、主梁數量與大梁寬度自動分配懸臂板寬與梁與梁間板寬（絕不超過全寬）')
        self._auto_w_btn.clicked.connect(self._auto_distribute_width)
        self._section_save_btn = QPushButton('💾 儲存斷面')
        self._section_save_btn.setToolTip('將目前調整好的斷面與欄杆設定寫回 Excel 總表並更新 cad.json（快捷鍵 Ctrl+S）')
        theme.send(self._section_save_btn)
        self._section_save_btn.setEnabled(False)
        self._section_save_btn.clicked.connect(self._save_edits)
        hl.addWidget(self._rule_hint_lbl, 1)
        outer.addWidget(helper)
        helper_btns = QWidget()
        hbf = theme.FlowLayout(helper_btns, hspacing=5, vspacing=4)
        hbf.addWidget(self._auto_w_btn)
        hbf.addWidget(self._section_save_btn)
        outer.addWidget(helper_btns)

        # 擴建／分組斷面控制列 ＋ 單一斷面主梁起算方向
        sp_cols = special_section_cols or {}
        sg_col = sp_cols['section_group'][0] if 'section_group' in sp_cols else 0
        ws_col = sp_cols['widened_section'][0] if 'widened_section' in sp_cols else 0
        sg_val = val_fn(sg_col, 'section_group')
        ws_val = val_fn(ws_col, 'widened_section')
        if sg_col > 0:
            self._original_values[sg_col] = sg_val
        if ws_col > 0:
            self._original_values[ws_col] = ws_val

        grp_bar = QHBoxLayout()
        grp_bar.setSpacing(5)
        grp_lbl = QLabel('斷面分組(擴建)：')
        grp_lbl.setStyleSheet('color:#334155; font-size:9pt; font-weight:bold;')
        self._group_edit = QLineEdit(sg_val)
        self._group_edit.setPlaceholderText('留空=單一；填 2+3 / 3+2 / 0+3 後按套用')
        self._group_edit.setToolTip(
            '一般橋留空即可；併聯擴建橋請填入各段主梁數（如 2+3、3+2、1+3+1，0 代表實心板擴建段），輸入完成後按「✓ 套用」或 Enter 執行'
        )
        self._group_edit.setMaximumWidth(195)
        self._applied_section_group = sg_val.strip()
        self._group_edit.textChanged.connect(self._on_group_text_edited)
        self._group_edit.returnPressed.connect(self._apply_section_group)
        if sg_col > 0:
            self._editors[sg_col] = ('section_group', self._group_edit)
        else:
            self._virtual_editors['section_group'] = self._group_edit
            self._virtual_originals['section_group'] = sg_val
        self._by_key['section_group'] = self._group_edit

        self._apply_group_btn = QPushButton('✓ 套用')
        self._apply_group_btn.setToolTip('確認執行上方輸入的斷面分組（輸入完成後按此鈕或 Enter，避免打字過程誤觸）')
        self._apply_group_btn.setEnabled(False)
        self._apply_group_btn.clicked.connect(self._apply_section_group)

        preset_btn = QToolButton()
        preset_btn.setText('⚡ 分組')
        preset_btn.setToolTip('依目前主梁數量快速切分常見擴建分組（點選即直接套用）')
        preset_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        preset_menu = QMenu(preset_btn)
        preset_menu.aboutToShow.connect(lambda m=preset_menu: self._populate_group_presets(m))
        preset_btn.setMenu(preset_menu)

        self._single_origin_lbl = QLabel('起算：')
        self._single_origin_lbl.setStyleSheet('color:#475569; font-size:9pt;')
        self._single_origin_box = WheelSafeCombo()
        self._single_origin_box.addItem('左→右 (G1起)', ORIGIN_LEFT)
        self._single_origin_box.addItem('右→左 (右G1)', ORIGIN_RIGHT)
        self._single_origin_box.setToolTip('單一斷面主梁 G1 起始側（會標註於斷面圖與 cad.json）')
        self._single_origin_box.currentIndexChanged.connect(lambda _i: self._refresh_section_view())

        grp_host = QWidget()
        grp_flow = theme.FlowLayout(grp_host, hspacing=5, vspacing=4)
        self._group_edit.setMinimumWidth(150)
        for w_ in (grp_lbl, self._group_edit, self._apply_group_btn, preset_btn,
                   self._single_origin_lbl, self._single_origin_box):
            grp_flow.addWidget(w_)
        outer.addWidget(grp_host)

        # 隱藏的 widened_section 儲存框（與 Excel「擴建斷面資料」欄雙向綁定）
        self._widened_store_edit = QLineEdit(ws_val)
        self._widened_store_edit.hide()
        if ws_col > 0:
            self._editors[ws_col] = ('widened_section', self._widened_store_edit)
        else:
            self._virtual_editors['widened_section'] = self._widened_store_edit
            self._virtual_originals['widened_section'] = ws_val
        self._by_key['widened_section'] = self._widened_store_edit
        outer.addWidget(self._widened_store_edit)

        # PCI 專用套用列（僅在預力混凝土 I 型梁或手動切到 PCI 時顯示）
        self._pci_row_widget = QFrame()
        self._pci_row_widget.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #93c5fd; border-radius:4px;}')
        pl = QHBoxLayout(self._pci_row_widget)
        pl.setContentsMargins(6, 4, 6, 4)
        pl.setSpacing(6)
        pl.addWidget(QLabel('PCI 預力I梁（表4）：'))
        self._pci_type_box = WheelSafeCombo()
        self._pci_type_box.addItem('自動（依跨徑判讀）', '')
        for pt in PCI_TYPE_ORDER:
            self._pci_type_box.addItem(pt, pt)
        self._pci_type_box.currentIndexChanged.connect(lambda _i: self._apply_pci_from_height(force=True))
        apply_pci_btn = QPushButton('⚡ 依跨徑套用 PCI 尺寸')
        apply_pci_btn.setToolTip('依橋梁跨徑與大梁高度套用公路總局表 4 之 PCI 細部尺寸')
        apply_pci_btn.clicked.connect(lambda: self._apply_pci_from_height(force=True))
        pl.addWidget(self._pci_type_box)
        pl.addWidget(apply_pci_btn)
        pl.addStretch()
        outer.addWidget(self._pci_row_widget)

    def _add_short_fields(self, outer, short_items, val_fn, is_section_group: bool):
        """1) 3 欄緊湊短數字欄位。"""
        g3 = QGridLayout()
        g3.setHorizontalSpacing(6)
        g3.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(short_items):
            r, c = divmod(idx, 3)
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = _field_label(label)
            ed = QLineEdit(value)
            ed.setMaximumWidth(86)
            ed.setMinimumWidth(56)
            ed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ed.setStyleSheet('font-family: Consolas, "Cascadia Mono", "Microsoft JhengHei UI", monospace;')
            if key == 'serial':
                ed.setReadOnly(True)
                ed.setStyleSheet('background:#f1f5f9; color:#64748b; font-family: Consolas, monospace;')
            elif key == 'cantilever_width':
                ed.setToolTip('輸入懸臂板寬後，自動依剩餘寬度與主梁數量換算梁與梁間距與梁與梁間板寬')
            elif key == 'railing_spacing':
                ed.setPlaceholderText('0.5')
                ed.setToolTip('塊狀護欄(間隔式) 兩座護欄間之淨距（預設 0.5 m 一處）')
            elif key in _HAUNCH_FIELDS:
                ed.setPlaceholderText('手動')
                ed.setToolTip('箱涵連接角斜板的水平寬／垂直高，斜度依兩者繪製，上、下分別輸入；只能手動輸入。\n'
                              '只填一項以 45° 繪製；填 0 為無斜板；只填上或下一組時另一組同尺寸；全部空白時僅畫示意截角')
            elif key in _CULVERT_FIELDS:
                ed.setPlaceholderText('同頂板' if key == 'bottom_slab' else '0.35')
                ed.setToolTip('箱涵專用；空白時以灰字預設值繪圖，請依竣工圖或現場量測填入')
            ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            g3.addWidget(lbl, r, c * 2)
            g3.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            elif key in ('girder_spacing', 'railing_spacing', *_CULVERT_FIELDS):
                self._virtual_editors[key] = ed
                self._virtual_originals[key] = value
            self._by_key[key] = ed
            if is_section_group:
                self._section_short_pairs.append((key, lbl, ed))
        for c in range(3):
            g3.setColumnStretch(c * 2 + 1, 1)
        if is_section_group:
            self._section_short_grid = g3
        outer.addLayout(g3)
        self._register_resp_grid(g3, 3, 170)

    def _add_medium_fields(self, outer, med_items, val_fn):
        """2) 2 欄中等文字／下拉欄位（護欄型式下拉、材質／梁型自動完成）。"""
        g2 = QGridLayout()
        g2.setHorizontalSpacing(8)
        g2.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(med_items):
            r, c = divmod(idx, 2)
            value = val_fn(col, key)
            lbl = _field_label(label)
            if key == 'railing_type':
                ed = WheelSafeCombo()
                ed.addItems(list(RAILING_TYPES))
                ed.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                ed.setMinimumContentsLength(14)
                ed.setToolTip('選擇 9 種護欄型式（紐澤西 Type-A/B 含加裝單管、穿透式雙/三管、舊式穿透、塊狀連續/間隔式），即時反映於右側斷面圖與 cad.json')
                norm_v = normalize_railing_type(value)
                idx_r = ed.findText(norm_v)
                ed.setCurrentIndex(idx_r if idx_r >= 0 else 0)
                if col > 0:
                    self._original_values[col] = norm_v
                ed.currentTextChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            else:
                if col > 0:
                    self._original_values[col] = value
                ed = QLineEdit(value)
                if key == 'girder_material':
                    ed.setPlaceholderText('預力混凝土／鋼筋混凝土／鋼結構')
                    comp = QCompleter(['預力混凝土', '鋼筋混凝土', '鋼結構'], ed)
                    comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                    ed.setCompleter(comp)
                elif key == 'structure_type':
                    ed.setPlaceholderText('網站基本資料的結構型式')
                    ed.setToolTip('取自網站基本資料；主梁型式空白時，填「箱涵」類即依箱涵製圖')
                elif key == 'girder_type':
                    comp = QCompleter(['實心板梁', 'I型梁', 'T型梁', '箱型梁'], ed)
                    ed.setCompleter(comp)
                ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            g2.addWidget(lbl, r, c * 2)
            g2.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            elif key in ('railing_type', 'structure_type'):
                self._virtual_editors[key] = ed
                self._virtual_originals[key] = self._widget_text(ed)
            self._by_key[key] = ed
            self._medium_pairs[key] = (g2, lbl, ed)
        g2.setColumnStretch(1, 1)
        g2.setColumnStretch(3, 1)
        outer.addLayout(g2)
        self._register_resp_grid(g2, 2, 250)

    def _add_compact_multiline_fields(self, outer, compact_multi_items, val_fn):
        """3) 2 欄精簡自動高度欄位（梁下淨高等）。"""
        gh = QGridLayout()
        gh.setHorizontalSpacing(8)
        gh.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(compact_multi_items):
            r, c = divmod(idx, 2)
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = _field_label(label)
            ed = _AutoHeightPlainTextEdit(min_lines=1, max_height=110)
            ed.setPlainText(value)
            ed.textChanged.connect(lambda k=key: self._on_field_changed(k))
            gh.addWidget(lbl, r, c * 2)
            gh.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            self._by_key[key] = ed
        gh.setColumnStretch(1, 1)
        gh.setColumnStretch(3, 1)
        outer.addLayout(gh)
        self._register_resp_grid(gh, 2, 250)

    def _add_multiline_fields(self, outer, multi_items, val_fn, is_section_group: bool):
        """4) 全寬自動高度多行文字欄位。"""
        gm = QGridLayout()
        gm.setHorizontalSpacing(8)
        gm.setVerticalSpacing(5)
        for r, (col, key, label) in enumerate(multi_items):
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = _field_label(label, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            max_h = 110 if key in ('pci_dimensions', 'section') else 360
            ed = _AutoHeightPlainTextEdit(min_lines=1, max_height=max_h)
            ed.setPlainText(value)
            ed.textChanged.connect(lambda k=key: self._on_field_changed(k))
            gm.addWidget(lbl, r, 0)
            gm.addWidget(ed, r, 1)
            if col > 0:
                self._editors[col] = (key, ed)
            self._by_key[key] = ed
            if is_section_group:
                self._section_multi_pairs.append((key, lbl, ed))
        gm.setColumnStretch(1, 1)
        outer.addLayout(gm)

    def _add_railing_group(self, val_fn, special_cols: dict):
        """舊式穿透式護欄細部；只在護欄型式為舊式穿透式時顯示。"""
        col = special_cols.get('railing_detail', (0, ''))[0]
        val = val_fn(col, 'railing_detail')
        self._rail_store_edit = QLineEdit(val)
        self._rail_store_edit.hide()
        if col > 0:
            self._original_values[col] = val
            self._editors[col] = ('railing_detail', self._rail_store_edit)
        else:
            self._virtual_editors['railing_detail'] = self._rail_store_edit
            self._virtual_originals['railing_detail'] = val
        self._by_key['railing_detail'] = self._rail_store_edit
        box = _CollapsibleGroupBox(_RAIL_GROUP, self.form_host, collapsed=_RAIL_GROUP in self._collapsed_groups)
        self._group_boxes[_RAIL_GROUP] = box
        box.toggled_collapse.connect(lambda c: self._on_group_collapse_toggled(_RAIL_GROUP, c, diagram_tab=TAB_SIDE))
        lay = box.body_layout()
        lay.addWidget(self._rail_store_edit)
        box.mark_always_hidden(self._rail_store_edit)
        self._rail_editor = RailingEditor(box)
        self._rail_editor.set_text(val)
        self._rail_editor.other_bridges = self._other_railings
        self._rail_editor.text_changed.connect(self._on_railing_detail_changed)
        lay.addWidget(self._rail_editor)
        box.apply_initial_collapse()
        self.form_layout.addWidget(box)

    def _add_diaphragm_and_pier_groups(self, val_fn, special_cols: dict):
        """於橫斷面區下方建立「橫隔梁配置（橋面板平面圖）」與「橋墩與防落設施設計」兩個專屬表單群組。"""
        # 1. 橫隔梁配置
        dd_col = special_cols.get('diaphragm_data', (0, ''))[0]
        dd_val = val_fn(dd_col, 'diaphragm_data')
        if dd_col > 0:
            self._original_values[dd_col] = dd_val
        self._diaphragm_store_edit = QLineEdit(dd_val)
        self._diaphragm_store_edit.hide()
        if dd_col > 0:
            self._editors[dd_col] = ('diaphragm_data', self._diaphragm_store_edit)
        else:
            self._virtual_editors['diaphragm_data'] = self._diaphragm_store_edit
            self._virtual_originals['diaphragm_data'] = dd_val
        self._by_key['diaphragm_data'] = self._diaphragm_store_edit

        d_title = _DIAPHRAGM_GROUP
        d_box = _CollapsibleGroupBox(d_title, self.form_host, collapsed=d_title in self._collapsed_groups)
        self._group_boxes[d_title] = d_box
        d_box.toggled_collapse.connect(
            lambda c, t=d_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_PLAN)
        )
        d_lay = d_box.body_layout()
        d_lay.addWidget(self._diaphragm_store_edit)
        d_box.mark_always_hidden(self._diaphragm_store_edit)
        self._diaphragm_editor = DiaphragmEditor(d_box)
        self._diaphragm_editor.spec_changed.connect(self._on_diaphragm_spec_changed)
        self._diaphragm_editor.view_plan_requested.connect(self._open_plan_diagram_tab)
        d_lay.addWidget(self._diaphragm_editor)
        d_box.apply_initial_collapse()
        self.form_layout.addWidget(d_box)

        # 2. 橋墩與防落設施設計
        pd_col = special_cols.get('pier_data', (0, ''))[0]
        pd_val = val_fn(pd_col, 'pier_data')
        if pd_col > 0:
            self._original_values[pd_col] = pd_val
        self._pier_store_edit = QLineEdit(pd_val)
        self._pier_store_edit.hide()
        if pd_col > 0:
            self._editors[pd_col] = ('pier_data', self._pier_store_edit)
        else:
            self._virtual_editors['pier_data'] = self._pier_store_edit
            self._virtual_originals['pier_data'] = pd_val
        self._by_key['pier_data'] = self._pier_store_edit

        p_title = '橋墩與防落設施設計（下構立面圖）'
        p_box = _CollapsibleGroupBox(p_title, self.form_host, collapsed=p_title in self._collapsed_groups)
        self._group_boxes[p_title] = p_box
        p_box.toggled_collapse.connect(
            lambda c, t=p_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_PIER)
        )
        p_lay = p_box.body_layout()
        p_lay.addWidget(self._pier_store_edit)
        p_box.mark_always_hidden(self._pier_store_edit)
        self._pier_editor = PierEditor(p_box)
        self._pier_editor.spec_changed.connect(self._on_pier_spec_changed)
        self._pier_editor.view_pier_requested.connect(self._open_pier_diagram_tab)
        p_lay.addWidget(self._pier_editor)
        p_box.apply_initial_collapse()
        self._pier_group_box = p_box
        self.form_layout.addWidget(p_box)

        # 3. 橋台設計（橋台立面圖）
        ad_col = special_cols.get('abutment_data', (0, ''))[0]
        ad_val = val_fn(ad_col, 'abutment_data')
        if ad_col > 0:
            self._original_values[ad_col] = ad_val
        self._abut_store_edit = QLineEdit(ad_val)
        self._abut_store_edit.hide()
        if ad_col > 0:
            self._editors[ad_col] = ('abutment_data', self._abut_store_edit)
        else:
            self._virtual_editors['abutment_data'] = self._abut_store_edit
            self._virtual_originals['abutment_data'] = ad_val
        self._by_key['abutment_data'] = self._abut_store_edit

        a_title = _ABUT_GROUP
        a_box = _CollapsibleGroupBox(a_title, self.form_host, collapsed=a_title in self._collapsed_groups)
        self._group_boxes[a_title] = a_box
        a_box.toggled_collapse.connect(
            lambda c, t=a_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_ABUT)
        )
        a_lay = a_box.body_layout()
        a_lay.addWidget(self._abut_store_edit)
        a_box.mark_always_hidden(self._abut_store_edit)
        self._abut_editor = AbutmentEditor(a_box)
        self._abut_editor.spec_changed.connect(self._on_abut_spec_changed)
        self._abut_editor.view_requested.connect(self._open_abut_diagram_tab)
        a_lay.addWidget(self._abut_editor)
        a_box.apply_initial_collapse()
        self.form_layout.addWidget(a_box)

    # ------------------------------------------------------------ 編輯狀態與回存

    def _forget_editors(self):
        """清掉表單欄位與專屬編輯區的參照。"""
        self._editors.clear()
        self._virtual_editors.clear()
        self._by_key.clear()
        self._original_values.clear()
        self._virtual_originals.clear()
        self._pci_row_widget = None
        self._pci_type_box = None
        self._rule_hint_lbl = None
        self._auto_w_btn = None
        self._section_save_btn = None
        self._section_short_grid = None
        self._section_short_pairs = []
        self._resp_grids = []
        self._section_multi_pairs = []
        self._medium_pairs = {}
        self._last_visible_short_keys = None
        self._widened_hint_lbl = None
        self._group_edit = None
        self._apply_group_btn = None
        self._applied_section_group = ''
        self._widened_store_edit = None
        self._widened_editor = None
        self._rail_editor = None
        self._diaphragm_store_edit = None
        self._diaphragm_editor = None
        self._pier_store_edit = None
        self._pier_group_box = None
        self._pier_editor = None
        self._abut_store_edit = None
        self._abut_editor = None
        self._single_origin_lbl = None
        self._single_origin_box = None

    def _clear_form(self):
        self._forget_editors()
        self._widened_hints = []
        while self.form_layout.count():
            item = self.form_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()                        # 不先 setParent(None)：會讓每個欄位重套一次樣式
                w.deleteLater()

    def _widget_text(self, widget: QWidget) -> str:
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText().strip()
        if isinstance(widget, QComboBox):
            return widget.currentText().strip()
        if isinstance(widget, QLineEdit):
            return widget.text().strip()
        return ''

    def _collect_edits(self) -> dict[int | str, str]:
        changed: dict[int | str, str] = {}
        for col, (_key, w) in self._editors.items():
            cur = self._widget_text(w)
            orig = str(self._original_values.get(col, '') or '').strip()
            if cur != orig:
                changed[col] = cur
        for vkey, w in self._virtual_editors.items():
            cur = self._widget_text(w)
            orig = str(self._virtual_originals.get(vkey, '') or '').strip()
            if cur != orig:
                changed[vkey] = cur
        return changed

    def _on_field_changed(self, key: str = ''):
        if self._loading_form or self._syncing_fields:
            return
        if key == 'railing_type':
            if normalize_railing_type(self._text_of_key('railing_type')) == RAILING_BLOCK_SPACED:
                if not self._text_of_key('railing_spacing'):
                    self._set_text_of_key('railing_spacing', fmt_num(DEFAULT_RAILING_SPACING, 2))
        if key == 'girder_type':
            self._apply_solid_slab_rule(mark_dirty=True)
        if key in ('girder_height', 'girder_material', 'distribution') and \
                classify_section_kind(self._text_of_key('girder_type'), self._text_of_key('girder_material')) == KIND_PCI:
            if to_float(self._text_of_key('girder_height')):
                self._apply_pci_from_height(force=False)
        if key == 'cantilever_width':
            self._sync_from_cantilever()
        elif key in ('girder_width', 'full_width', 'girder_count'):
            if to_float(self._text_of_key('cantilever_width')) is not None:
                self._sync_from_cantilever()
            elif key == 'girder_width':
                self._sync_spacing_and_slab(key)
        elif key in ('girder_spacing', 'inner_slab_width'):
            self._sync_spacing_and_slab(key)
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _set_dirty(self, dirty: bool):
        self._dirty = dirty
        self.dirty_badge.setVisible(dirty)
        can_save = dirty and self._current_bridge is not None
        self.save_btn.setEnabled(can_save)
        self.revert_btn.setEnabled(can_save)
        if self._section_save_btn is not None:
            self._section_save_btn.setEnabled(can_save)

    def _save_edits(self):
        if self._current_bridge is None:
            return
        if self._group_edit is not None and self._group_edit.text().strip() != self._applied_section_group:
            if not self._apply_section_group():
                return
        if self._section_model.exceeds_full_width:
            detail_msg = '\n'.join(self._section_model.warnings) if self._section_model.warnings else (
                f'目前斷面寬度分配 ({self._section_model.allocated_width:.2f} m) 已超過全寬 '
                f'({self._section_model.full_width:.2f} m，超出 +{self._section_model.width_diff:.2f} m)。'
            )
            QMessageBox.warning(
                self, '斷面尺寸超過全寬',
                f'{detail_msg}\n\n請修正寬度分配（或按「⚡ 自動分配」）後再儲存回總表。',
            )
            return
        edits = self._collect_edits()
        if not edits:
            self._set_dirty(False)
            return
        self.save_edits_requested.emit(self._current_bridge, edits)

    def mark_saved(self):
        for col, (_key, w) in self._editors.items():
            self._original_values[col] = self._widget_text(w)
        for vkey, w in self._virtual_editors.items():
            self._virtual_originals[vkey] = self._widget_text(w)
        self._set_dirty(False)

    def _revert_edits(self):
        self._loading_form = True
        for col, (_key, w) in self._editors.items():
            self._restore_widget_val(w, self._original_values.get(col, ''))
        for vkey, w in self._virtual_editors.items():
            self._restore_widget_val(w, self._virtual_originals.get(vkey, ''))
        self._loading_form = False
        if self._group_edit is not None:
            self._applied_section_group = self._group_edit.text().strip()
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(False)
            self._apply_group_btn.setStyleSheet('')
        self._sync_widened_editor_from_fields(rebuild=True)
        self._refresh_section_view()
        self._set_dirty(False)

    @staticmethod
    def _restore_widget_val(w: QWidget, val: str):
        if isinstance(w, QPlainTextEdit):
            w.setPlainText(val)
        elif isinstance(w, QComboBox):
            idx = w.findText(val)
            if idx >= 0:
                w.setCurrentIndex(idx)
            elif w.isEditable():
                w.setCurrentText(val)
        elif isinstance(w, QLineEdit):
            w.setText(val)
