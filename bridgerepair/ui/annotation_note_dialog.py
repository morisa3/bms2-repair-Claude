"""缺失標註備註視窗（在圖面上連點兩下開啟）。

依個人出圖習慣編寫引線說明：No.／維修位置／劣化類型／維修工法／數量算式；可從劣化照片標題或
最新期劣化帶入維修位置與劣化類型，並設定輸出分組（同一張圖可依分組重複出圖）、90° 轉折側面高度
與尺寸線位置。下方即時預覽引線說明文字。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.qty_table import clean_method_label, contract_names, split_methods
from ..core.leader_layout import AUTO_SIDE, dims_pos, leader_pos, set_leader_pos
from ..core.annotations import (
    DEFAULT_LOCATIONS,
    REPAIR_TYPE_CLEAN,
    SECTION_ABUT_GROUPS,
    VIEW_SECTION,
    UNIT_LABELS,
    UNIT_M3,
    VIEW_PLAN,
    DefectAnnotation,
    abut_group_of,
    allowed_wrap_sides,
    plan_diaphragm_of,
    wrap_side_labels,
    callout_group_key,
    number_peers,
    is_rail_inner,
    default_deterioration,
    default_method,
    holds_group_location,
    deterioration_options,
    menu_repair_types,
    method_options,
    normalize_repair_type,
    parse_photo_caption,
    shares_callout,
    short_name,
    shown_group,
    stored_group,
    side_note_on_plan,
    side_notes_for_plan,
    squash,
    trim_location,
    unit_of,
)

PRESET_GROUPS = ('橋面板', '主梁', '橫隔梁', '護欄', '橋墩', 'A1橋台', 'A2橋台', '支承', '伸縮縫')


class _BreakableTextEdit(QPlainTextEdit):
    """支援按 Enter 或點「↵ 斷句」手動換行的精簡多行輸入框，同時相容 QLineEdit 的 text/setText 介面。"""

    def __init__(self, text: str = '', *, height: int = 44, parent=None):
        super().__init__(text or '', parent)
        self.setFixedHeight(height)
        self.setTabChangesFocus(True)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str):
        self.setPlainText(text or '')

    def insert_break(self):
        cur = self.textCursor()
        cur.insertText('\n')
        self.setTextCursor(cur)
        self.setFocus()


class AnnotationNoteDialog(QDialog):
    """編輯單筆缺失標註的引線說明；accept 後以 result_annotation() 取回修改後的標註。"""

    def __init__(self, ann: DefectAnnotation, *, siblings: list[DefectAnnotation] | None = None,
                 ref_width_m: float = 8.5, photos: list[dict] | None = None, targets: list[dict] | None = None,
                 groups: list[str] | None = None, plan_model=None, parent=None, horiz: bool = False):
        super().__init__(parent)
        self._horiz = bool(horiz)            # 引線位置與尺寸線編輯目前方向那一組
        self.setWindowTitle(f'缺失備註 — {ann.target_no or ann.id}')
        scr = self.screen()
        self.resize(620, min(780, scr.availableGeometry().height() - 60) if scr is not None else 780)
        self._orig = ann
        self._siblings = [a for a in (siblings or []) if a.id != ann.id]
        self._ann_pos = next((i for i, a in enumerate(siblings or []) if a.id == ann.id), 0)     # 維持與圖面相同的排列順序
        self._no_peers = number_peers([ann, *self._siblings], ann)      # 改編號時一起改的標註
        self._ref_w = float(ref_width_m or 8.5)
        self._plan_model = plan_model
        self._photos = list(photos or [])
        self._targets = list(targets or [])
        self._photo_refs: list[str] = list(getattr(ann, 'photo_refs', None) or ())

        lay = QVBoxLayout(self)
        tip = QLabel('連點兩下標註即可開啟；同編號或已合併引線群組的缺失會共用一則引線說明。')
        tip.setStyleSheet('color:#475569;')
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self._build_source_row(lay)

        form = QFormLayout()
        self._build_kind_rows(ann, form, groups)

        self._build_text_rows(ann, form)

        self._build_wrap_row(ann, form, plan_model)

        self._build_leader_row(ann, form)

        self._build_dim_row(ann, form)

        self.note_edit = _BreakableTextEdit(ann.note, height=52)
        form.addRow('備註', self._with_break_btn(self.note_edit))
        lay.addLayout(form)

        self._build_preview_and_buttons(lay)

        self._connect_signals()

    def _build_source_row(self, lay):
        """從劣化照片／劣化紀錄帶入維修位置與劣化類型的下拉選單與「帶入」鈕。"""
        # 從劣化照片／劣化紀錄帶入
        src_row = QHBoxLayout()
        self.src_box = self._elastic_combo()
        self.src_box.addItem('（從劣化照片或最新期劣化帶入維修位置與劣化類型）', None)
        for ph in self._photos:
            cap = str(ph.get('caption') or ph.get('filename') or '').replace('%%U', '')
            fn = str(ph.get('filename') or cap)
            if cap:
                self.src_box.addItem(f'📷 {cap}', ('photo', cap, fn))
        for t in self._targets:
            self.src_box.addItem(f'📋 {t.get("label") or t.get("deterioration")}', ('target', t))
        self.src_btn = QPushButton('帶入')
        self.src_btn.clicked.connect(self._apply_source)
        self.photo_clear_btn = QPushButton('清除照片關聯')
        self.photo_clear_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.photo_clear_btn.clicked.connect(self._clear_photo_refs)
        src_row.addWidget(self.src_box, 1)
        src_row.addWidget(self.src_btn)
        src_row.addWidget(self.photo_clear_btn)
        lay.addLayout(src_row)
        self._update_photo_refs_ui()

    def _update_photo_refs_ui(self):
        """顯示目前已關聯的照片（CAD 照片標題依此冠上本缺失 No.x）；無關聯時停用清除鈕。"""
        refs = list(self._photo_refs)
        self.photo_clear_btn.setEnabled(bool(refs))
        self.photo_clear_btn.setText(f'清除照片關聯 ({len(refs)})' if refs else '清除照片關聯')
        self.photo_clear_btn.setToolTip(
            '已關聯照片（出圖時照片標題冠上本缺失編號）：\n' + '\n'.join(f'・{r}' for r in refs)
            if refs else '尚未關聯照片：從左側下拉選擇 📷 照片後按「帶入」即可關聯')

    def _clear_photo_refs(self):
        self._photo_refs.clear()
        self._update_photo_refs_ui()

    def _build_kind_rows(self, ann, form, groups):
        """編號、種類＋計價單位、輸出分組。"""
        self.no_edit = QLineEdit(ann.target_no)
        self.no_edit.setPlaceholderText('No.1')
        form.addRow('編號 No.', self.no_edit)

        self.kind_box = QComboBox()
        self._fill_kind_box(normalize_repair_type(ann.repair_type))
        self.unit_box = QComboBox()
        for u_val, u_lbl in UNIT_LABELS.items():
            self.unit_box.addItem(u_lbl, u_val)
        uidx = self.unit_box.findData(ann.unit)
        self.unit_box.setCurrentIndex(uidx if uidx >= 0 else max(0, self.unit_box.findData(unit_of(ann.repair_type))))
        self.unit_box.setToolTip('可手動切換計價單位（例：其他損傷可依工項選 m、m²、m³、處或座；m³＝面積×修補深度）')
        kind_row = QWidget()
        kr = QHBoxLayout(kind_row)
        kr.setContentsMargins(0, 0, 0, 0)
        kr.setSpacing(6)
        kr.addWidget(self.kind_box, 1)
        kr.addWidget(QLabel('單位:'))
        kr.addWidget(self.unit_box)
        form.addRow('種類', kind_row)
        self._build_depth_row(ann, form)

        self.group_box = QComboBox()
        self.group_box.setEditable(True)
        self.group_box.addItem('')
        for g in list(dict.fromkeys([g for g in (groups or []) if g not in SECTION_ABUT_GROUPS] + list(PRESET_GROUPS))):
            self.group_box.addItem(g)
        self.group_box.setCurrentText(shown_group(ann.view, ann.output_group) or (abut_group_of(ann, self._plan_model) if ann.view != VIEW_SECTION else ''))
        self.group_box.setToolTip('輸出分組：空白＝畫在預設圖面；填入分組名稱（例 橋面板、橫隔梁）後，出圖排版的圖面清單會多出\n'
                                  '「橋面板修復平面示意圖」等可另外插入的同一張圖，只畫該分組的缺失。相同名稱＝合併輸出，不同名稱＝分開輸出')
        self.group_box.setEnabled(not is_rail_inner(ann))          # 護欄內側視圖的標註固定畫在該圖
        form.addRow('輸出分組', self.group_box)

    def _fill_kind_box(self, rtype: str):
        self.kind_box.blockSignals(True)
        self.kind_box.clear()
        for key, _u, short in menu_repair_types():
            self.kind_box.addItem(short, key)
        if self.kind_box.findData(rtype) < 0:            # 已從選單移除、仍有標註使用的自訂樣態
            self.kind_box.addItem(short_name(rtype), rtype)
        self.kind_box.setCurrentIndex(self.kind_box.findData(rtype))
        self.kind_box.blockSignals(False)

    def _build_depth_row(self, ann, form):
        """修補深度（cm）與即時面積／體積，填入深度後引線算式附上 V＝面積×深度。"""
        self.depth_spin = QDoubleSpinBox()
        self.depth_spin.setRange(0.0, 150.0)
        self.depth_spin.setDecimals(1)
        self.depth_spin.setSingleStep(1.0)
        self.depth_spin.setSuffix(' cm')
        self.depth_spin.setSpecialValueText('未填')
        self.depth_spin.setValue(round(float(ann.depth_m or 0.0) * 100.0, 1))
        self.depth_spin.setToolTip('修補深度／厚度（例 剝落深 5cm）：填入後計算體積 V＝展開寬×長×深度（m³）。\n'
                                   '單位維持 m² 時引線算式另附體積；單位選「體積 (m³)」時改以體積計價')
        self.volume_lbl = QLabel()
        self.volume_lbl.setStyleSheet('color:#475569;')
        depth_row = QWidget()
        dr = QHBoxLayout(depth_row)
        dr.setContentsMargins(0, 0, 0, 0)
        dr.setSpacing(6)
        dr.addWidget(self.depth_spin)
        dr.addWidget(self.volume_lbl, 1)
        form.addRow('修補深度', depth_row)

    def _update_volume_label(self, ann: DefectAnnotation):
        area = f'A={ann.area_m2:.2f}m²'
        if ann.depth_m > 0:
            self.volume_lbl.setText(f'{area}，V={ann.volume_m3:.2f}m³')
        elif ann.unit == UNIT_M3:
            self.volume_lbl.setText(f'{area}，⚠ 以體積計價須填修補深度')
        else:
            self.volume_lbl.setText(area)

    def _build_text_rows(self, ann, form):
        """維修位置、劣化類型、維修工法（含預設工法選單）文字框。"""
        self._auto_loc = ''                # 目前自動帶入的維修位置
        self._whole: dict = {}             # 維修位置欄是整則引線的文字（含側面缺失的群組）時：該群組的 ids 與 codes
        self._auto_filled: set = set()     # 內容仍為自動帶入、使用者未改過的欄位
        self.loc_edit = _BreakableTextEdit(ann.custom_location_raw, height=56)
        self.loc_edit.setToolTip('自動帶入目前標註（合併者含全部）的維修位置，可直接修改或斷句。\n'
                                 '沒改文字（含只加斷句）時，標註移動後位置仍自動更新；清空則恢復自動')
        self.loc_edit.setPlaceholderText(ann.component_code or '例 S1、S2橋面板-中間（可按 Enter 斷句）')
        form.addRow('維修位置', self._with_break_btn(self.loc_edit))
        self.det_edit = _BreakableTextEdit(ann.deterioration, height=40)
        self.meth_edit = _BreakableTextEdit(ann.method, height=62)
        self.meth_edit.setToolTip('「詳圖ST-x」填標準圖的原圖號；輸出時自動換成圖目錄（A-1）重編後的圖號，實際文字見下方預覽')
        self.meth_preset_box = self._elastic_combo()
        self.meth_preset_box.setToolTip('快速套用此工項的預設維修工法，套用後仍可於上方輸入框自由修改或按 Enter 斷句')
        self.meth_preset_box.activated.connect(self._apply_method_preset)
        self.meth_edit_presets_btn = QPushButton('✏ 編輯')
        self.meth_edit_presets_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.meth_edit_presets_btn.setToolTip('編輯缺失樣態、劣化類型與維修工法清單（第一行＝預設；存於設定檔，所有橋梁通用）')
        self.meth_edit_presets_btn.clicked.connect(self._edit_method_presets)
        meth_extra = QWidget()
        mx = QHBoxLayout(meth_extra)
        mx.setContentsMargins(0, 0, 0, 0)
        mx.setSpacing(4)
        mx.addWidget(self.meth_preset_box, 1)
        mx.addWidget(self.meth_edit_presets_btn)
        self.meth_add_box = self._elastic_combo()
        self.meth_add_box.setToolTip('同一處缺失要做兩種以上工法時使用：選取後接在下一行，預算書與數量統計會各列一項。\n可輸入關鍵字搜尋預設工法與契約工項')
        self.meth_add_box.setEditable(True)
        self.meth_add_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.meth_add_box.lineEdit().setPlaceholderText('＋ 加入下一個工法（可輸入關鍵字搜尋契約工項）')
        comp = self.meth_add_box.completer()
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.meth_add_box.activated.connect(self._add_method)
        self.det_preset_box = self._elastic_combo()
        self.det_preset_box.setToolTip('快速套用此樣態的劣化類型文字，套用後仍可修改')
        self.det_preset_box.activated.connect(self._apply_det_preset)
        det_box = QWidget()
        dv = QVBoxLayout(det_box)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(4)
        dv.addWidget(self._with_break_btn(self.det_edit))
        dv.addWidget(self.det_preset_box)
        form.addRow('劣化類型', det_box)
        meth_box = QWidget()                # 預設工法另起一行，輸入框不會被長選項擠窄
        mv = QVBoxLayout(meth_box)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(4)
        mv.addWidget(self._with_break_btn(self.meth_edit))
        mv.addWidget(meth_extra)
        mv.addWidget(self.meth_add_box)
        form.addRow('維修工法', meth_box)

    def _build_wrap_row(self, ann, form, plan_model):
        """90° 轉折（主梁側面 H、懸臂端面 h、橫隔梁正／背面），依標註位置決定可否啟用。"""
        is_dia = ann.is_diaphragm or plan_diaphragm_of(ann, plan_model) is not None
        lbl_l, lbl_r = wrap_side_labels(is_dia)
        self.wrap_row = QWidget()
        wr = QHBoxLayout(self.wrap_row)
        wr.setContentsMargins(0, 0, 0, 0)
        self.wrap_l = self._cm_spin(ann.wrap_left_m)
        self.wrap_r = self._cm_spin(ann.wrap_right_m)
        wr.addWidget(QLabel(lbl_l))
        wr.addWidget(self.wrap_l)
        wr.addWidget(QLabel(lbl_r))
        wr.addWidget(self.wrap_r)
        wr.addStretch(1)
        self.wrap_row.setToolTip('修補範圍轉折到側面（例 主梁底＋兩側 H、懸臂板底＋端面 h）；面積＝(寬＋左＋右)×長，'
                                 '左／右側視圖同步畫出側面範圍')
        if is_dia:
            self.wrap_row.setToolTip('橫隔梁：正面＝面向 A1 的一面，背面＝面向 A2 的一面；面積＝寬×(底寬＋正面＋背面)，'
                                     '端隔梁的正／背面同步畫在橋台立面圖')
        form.addRow('90° 轉折', self.wrap_row)
        if ann.view == VIEW_PLAN:
            if plan_model is not None:
                allow_l, allow_r = allowed_wrap_sides(ann, plan_model, self._ref_w)
                self.wrap_l.setEnabled(allow_l or ann.wrap_left_m > 0)
                self.wrap_r.setEnabled(allow_r or ann.wrap_right_m > 0)
                self.wrap_row.setEnabled(self.wrap_l.isEnabled() or self.wrap_r.isEnabled())
                if not (allow_l or allow_r):
                    self.wrap_row.setToolTip('主梁標註寬度＝梁寬時啟動雙側彎折；懸臂端緊貼橋緣時啟動該側彎折；橫隔梁標註貼齊隔梁邊時啟動正面／背面')
            else:
                self.wrap_row.setEnabled(True)
        else:
            self.wrap_row.setEnabled(False)

    def _build_leader_row(self, ann, form):
        """引線位置調整（右側／左側／上方／下方／雙引線置中 ＋ X/Y 偏移微調）。"""
        # 引線位置調整（右側／左側／上方／下方／雙引線置中 ＋ X/Y 偏移微調）
        ldr_row = QWidget()
        lr = QHBoxLayout(ldr_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.setSpacing(4)
        self.leader_side_box = QComboBox()
        for val, lbl in (
            ('', '預設（右側／清理置中）'),
            ('right', '右側'),
            ('left', '左側'),
            ('top', '上方'),
            ('bottom', '下方'),
            ('center', '雙引線置中'),
        ):
            self.leader_side_box.addItem(lbl, val)
        side0, dx0, dy0 = leader_pos(ann, True) if self._horiz else (ann.leader_side, ann.leader_dx, ann.leader_dy)
        if self._horiz:
            self.leader_side_box.setItemText(0, '自動排開（圖的上方）')
            side0 = '' if side0 == AUTO_SIDE else side0
        self._leader0 = (side0, round(float(dx0 or 0.0), 2), round(float(dy0 or 0.0), 2))
        lidx = self.leader_side_box.findData(side0)
        self.leader_side_box.setCurrentIndex(lidx if lidx >= 0 else 0)
        self.leader_dx_spin = QDoubleSpinBox()
        self.leader_dx_spin.setRange(-60.0, 60.0)
        self.leader_dx_spin.setDecimals(2)
        self.leader_dx_spin.setSingleStep(0.5)
        self.leader_dx_spin.setSuffix('m')
        self.leader_dx_spin.setValue(self._leader0[1])
        self.leader_dx_spin.setFixedWidth(92)
        self.leader_dy_spin = QDoubleSpinBox()
        self.leader_dy_spin.setRange(-60.0, 60.0)
        self.leader_dy_spin.setDecimals(2)
        self.leader_dy_spin.setSingleStep(0.5)
        self.leader_dy_spin.setSuffix('m')
        self.leader_dy_spin.setValue(self._leader0[2])
        self.leader_dy_spin.setFixedWidth(92)
        lr.addWidget(self.leader_side_box, 1)
        lr.addWidget(QLabel('X偏:'))
        lr.addWidget(self.leader_dx_spin)
        lr.addWidget(QLabel('Y偏:'))
        lr.addWidget(self.leader_dy_spin)
        form.addRow('引線位置（橫式）' if self._horiz else '引線位置', ldr_row)

    def _build_dim_row(self, ann, form):
        """水平／垂直尺寸線位置。"""
        dim_row = QWidget()
        dr = QHBoxLayout(dim_row)
        dr.setContentsMargins(0, 0, 0, 0)
        self.dim_h_box = QComboBox()
        self.dim_h_box.addItem('水平尺寸在下方', 'below')
        self.dim_h_box.addItem('水平尺寸在上方', 'above')
        self.dim_h_box.setCurrentIndex(1 if dims_pos(ann, self._horiz)[0] == 'above' else 0)
        self.dim_v_box = QComboBox()
        self.dim_v_box.addItem('垂直尺寸在左側', 'left')
        self.dim_v_box.addItem('垂直尺寸在右側', 'right')
        self.dim_v_box.setCurrentIndex(1 if dims_pos(ann, self._horiz)[1] == 'right' else 0)
        dr.addWidget(self.dim_h_box)
        dr.addWidget(self.dim_v_box)
        dr.addStretch(1)
        form.addRow('尺寸線位置（橫式）' if self._horiz else '尺寸線位置', dim_row)

    def _build_preview_and_buttons(self, lay):
        """同引線群組同步選項、引線說明預覽與確定／取消鈕。"""
        # 同引線群組同步選項（避免修改第 2 筆時不同步或被第 1 筆舊文字蓋掉）
        self.sync_group_cb = QCheckBox('同步「編號、維修位置、劣化類型、維修工法、備註、輸出分組」至同引線群組的其他標註')
        self.sync_group_cb.setChecked(True)
        self.sync_group_cb.setToolTip('編號只同步給同一則引線中原本同編號的標註（含側視圖）；取消勾選則只改這一筆')
        lay.addWidget(self.sync_group_cb)

        lay.addWidget(QLabel('引線說明預覽（同編號／同群組合併）：'))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setStyleSheet('font-family:"Microsoft JhengHei"; background:#f8fafc;')
        lay.addWidget(self.preview, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _connect_signals(self):
        """連接即時預覽與種類切換訊號，並以初始種類更新預設工法。"""
        self._fill_auto_texts(init=True)
        for w in (self.loc_edit, self.det_edit, self.meth_edit):
            w.textChanged.connect(lambda *_a, _w=w: self._auto_filled.discard(_w))
        for w in (self.no_edit, self.loc_edit, self.det_edit, self.meth_edit):
            w.textChanged.connect(self._refresh_preview)
        self.note_edit.textChanged.connect(self._refresh_preview)
        for sp in (self.wrap_l, self.wrap_r, self.depth_spin):
            sp.valueChanged.connect(self._refresh_preview)
        self.kind_box.currentIndexChanged.connect(self._on_kind_changed)
        self.unit_box.currentIndexChanged.connect(self._refresh_preview)
        self.group_box.currentTextChanged.connect(self._refresh_preview)
        self.sync_group_cb.toggled.connect(self._refresh_preview)
        self._on_kind_changed(init=True)

    @staticmethod
    def _elastic_combo() -> QComboBox:
        """選項文字很長的下拉選單：寬度隨視窗伸縮，不撐開或擠壓同列元件。"""
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(8)
        return box

    @staticmethod
    def _with_break_btn(editor: _BreakableTextEdit) -> QWidget:
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        rl.addWidget(editor, 1)
        brk = QPushButton('↵ 斷句')
        brk.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        brk.setToolTip('於游標處插入換行斷句（亦可直接在輸入框按 Enter 斷句），畫布與 CAD 同步分行顯示')
        brk.clicked.connect(editor.insert_break)
        rl.addWidget(brk)
        return row

    @staticmethod
    def _cm_spin(val_m: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(0.0, 300.0)
        sp.setDecimals(0)
        sp.setSingleStep(5)
        sp.setSuffix(' cm')
        sp.setValue(round(float(val_m or 0.0) * 100))
        return sp

    def _on_kind_changed(self, *_, init: bool = False):
        rtype = normalize_repair_type(self.kind_box.currentData())
        det = default_deterioration(rtype)
        meth = default_method(rtype)
        if not init:
            uidx = self.unit_box.findData(unit_of(rtype))
            if uidx >= 0:
                self.unit_box.blockSignals(True)
                self.unit_box.setCurrentIndex(uidx)
                self.unit_box.blockSignals(False)
        def_loc = DEFAULT_LOCATIONS.get(rtype, '')
        if def_loc and not self.loc_edit.text().strip():
            self.loc_edit.setPlaceholderText(def_loc)
        else:
            self.loc_edit.setPlaceholderText(self._orig.component_code or '例 S1、S2橋面板-中間')
        self.det_edit.setPlaceholderText(det or '劣化類型')
        self.meth_edit.setPlaceholderText(meth or '維修工法')
        for box, title, opts in ((self.meth_preset_box, '預設工法…', method_options(rtype)),
                                 (self.det_preset_box, '預設劣化類型…', deterioration_options(rtype))):
            box.blockSignals(True)
            box.clear()
            box.addItem(title, '')
            for opt in opts:
                box.addItem(opt, opt)
            box.setVisible(len(opts) > 1)
            box.blockSignals(False)
        every = [*method_options(rtype), *(m for k, *_ in menu_repair_types() for m in method_options(k)), *contract_names()]
        self.meth_add_box.clear()
        self.meth_add_box.addItems(list(dict.fromkeys(every)))
        self.meth_add_box.setCurrentIndex(-1)
        self._refresh_preview()

    def _edit_method_presets(self):
        """開啟缺失樣態與維修工法編輯頁；儲存後立即更新選單與預覽（文字空白者顯示新的預設）。"""
        from .repair_type_dialog import edit_repair_types

        rtype = str(self.kind_box.currentData() or '')
        if edit_repair_types(rtype, self):
            self._fill_kind_box(rtype)
            self._on_kind_changed(init=True)

    def _apply_det_preset(self, idx: int):
        val = str(self.det_preset_box.itemData(idx) or '').strip()
        if val:
            self.det_edit.setText(val)
        self.det_preset_box.setCurrentIndex(0)

    def _apply_method_preset(self, idx: int):
        val = str(self.meth_preset_box.itemData(idx) or '').strip()
        if val:
            self.meth_edit.setText(val)
        self.meth_preset_box.setCurrentIndex(0)

    def _add_method(self, idx: int):
        """把選取的工法接在下一行；工法欄空白時先寫入預設工法。"""
        new, now = self.meth_add_box.itemText(idx).strip(), self.meth_edit.text().rstrip() or default_method(self.kind_box.currentData())
        if new and clean_method_label(new) not in [clean_method_label(x) for x in split_methods(now)]:
            self.meth_edit.setText(f'{now}\n{new}' if now else new)
        QTimer.singleShot(0, lambda: self.meth_add_box.setCurrentIndex(-1))        # 自動完成會在這之後填回文字

    def _keeps_side_location(self) -> bool:
        """側面缺失各自標示里程（1G1-0.7L~2.2L），仍是自動位置時不被照片／劣化紀錄的構件名稱蓋掉。"""
        return side_note_on_plan(self._orig) and self._auto_loc != '' and squash(self.loc_edit.text()) == squash(self._auto_loc)

    def _apply_source(self):
        data = self.src_box.currentData()
        if not data:
            return
        kind = data[0]
        val = data[1]
        if kind == 'photo':
            fn = data[2] if len(data) > 2 else val
            ref_key = str(fn or val).strip()
            if ref_key and ref_key not in self._photo_refs:
                self._photo_refs.append(ref_key)
                self._update_photo_refs_ui()
            info = parse_photo_caption(val)
            if info['target_no'] and not self.no_edit.text().strip():
                self.no_edit.setText(info['target_no'])
            if info['location'] and not self._keeps_side_location():
                self.loc_edit.setText(info['location'])
            if info['deterioration']:
                self.det_edit.setText(info['deterioration'])
        else:
            t = val
            loc = f'{t.get("code") or ""}{t.get("component") or ""}'.strip()
            if loc and not self._keeps_side_location():
                self.loc_edit.setText(loc)
            if t.get('deterioration'):
                self.det_edit.setText(str(t['deterioration']))
            if t.get('method'):
                self.meth_edit.setText(str(t['method']))
            rt = t.get('repair_type')
            if rt:
                self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(rt)))

    def _group_of(self, ann: DefectAnnotation) -> list[DefectAnnotation]:
        """與 ann 併成同一則引線說明的標註（平面圖含側視圖的側面標註，側面標註含左右兩側），順序與圖面相同。"""
        key = callout_group_key(ann)
        others = [a for a in self._siblings if a.id != self._orig.id]
        no = ann.target_no.strip()
        if no and no != self._orig.target_no.strip() and self.sync_group_cb.isChecked():      # 編號整組一起改
            ids = {a.id for a in self._no_peers}
            others = [replace(a, target_no=no) if a.id in ids else a for a in others]
        others.insert(min(self._ann_pos, len(others)), ann)
        on_plan = side_note_on_plan(ann) and self._plan_model is not None
        view = VIEW_PLAN if on_plan else ann.view
        group = [a for a in others if callout_group_key(a) == key and a.view == view and a.span_index == ann.span_index]
        if view == VIEW_PLAN and self._plan_model is not None:
            group += [a for a in side_notes_for_plan(others, ann.span_index, self._plan_model) if callout_group_key(a) == key]
        return group or [ann]

    def _fill_auto_texts(self, *, init: bool = False):
        """維修位置、劣化類型、維修工法直接帶入文字框；使用者改過的欄位不動，編號或種類變更時更新未改過的欄位。"""
        from ..core.cad.callouts import auto_location_text, group_location_text, member_locations
        ann = self.result_annotation()
        group = self._group_of(ann)
        side = side_note_on_plan(ann)
        ref = self._callout_ref_w(ann)
        # 側面缺失與其他筆併成一則引線：欄位是整則引線的位置，不是這一筆的位置
        # 單獨一筆的側面缺失，位置本身只能寫成一行；有斷句時同樣存成引線的文字
        if (side or any(a.callout_loc for a in group)) and (
                len(group) > 1 or '\n' in trim_location(self.loc_edit.text()) or self._orig.callout_loc):
            self._whole = {'ids': [a.id for a in group], 'codes': member_locations(group, ref)}
            if len(group) == 1:              # 比對基準用這一筆原本存的位置，不是正在編輯的文字
                group = self._group_of(self.result_annotation())
                self._whole['codes'] = member_locations(group, ref)
            loc = group_location_text(group, ref, saved=False)
        else:
            self._whole = {}
            loc = auto_location_text([ann] if side else group, self._ref_w)
        rtype = normalize_repair_type(self.kind_box.currentData())
        det, meth = default_deterioration(rtype), default_method(rtype)
        peers = [a for a in group if a.id != ann.id]
        orig_loc = trim_location(self._orig.location_text)
        shown = {
            # 首次開啟：已存的斷句仍符合目前位置者沿用；同群組其他標註有自訂文字者帶入該文字（與引線說明一致）
            'loc': (orig_loc if orig_loc and squash(orig_loc) == squash(loc) else '')
                   or ('' if side else next((a.custom_location_raw for a in peers if a.custom_location and not a.from_side), '')),
            'det': next((a.deterioration.strip() for a in peers if a.deterioration.strip()), ''),
            'meth': next((a.method.strip() for a in peers if a.method.strip()), ''),
        }
        if self._whole:
            text = group_location_text([a if a.id != ann.id else replace(a, callout_loc=self._orig.callout_loc) if a.from_side else self._orig
                                        for a in group], ref)
            shown['loc'] = text if text != loc else ''
        self._auto_loc = loc
        for name, edit, auto in (('loc', self.loc_edit, loc), ('det', self.det_edit, det), ('meth', self.meth_edit, meth)):
            cur = new = trim_location(edit.text()) if name == 'loc' else edit.text().strip()
            if init and (not cur or (name == 'loc' and self._whole)):
                new = shown[name] or auto
                if not shown[name]:
                    self._auto_filled.add(edit)
            elif edit in self._auto_filled:
                new = auto
            if new != cur:
                edit.blockSignals(True)
                edit.setText(new)
                edit.blockSignals(False)

    def _location_fields(self) -> tuple[str, str]:
        """(location_text, location_auto)：與自動文字相同者不存（位置持續自動更新），只加斷句者另記自動文字。"""
        if self._whole:                      # 整則引線的文字存在 callout_loc，單筆的位置不動
            own = self._orig
            stale = holds_group_location(own, self._ref_w)
            return ('', '') if stale else (own.location_text, own.location_auto)
        txt = trim_location(self.loc_edit.text())
        if not self._auto_loc or squash(txt) != squash(self._auto_loc):
            return txt, ''
        if txt == self._auto_loc or side_note_on_plan(self._orig):
            return '', ''
        return txt, squash(self._auto_loc)

    def whole_location(self) -> dict | None:
        """整則引線的維修位置（callout_loc）；與自動文字相同＝空字典。欄位只屬於單筆標註時為 None。"""
        if not self._whole:
            return None
        txt = trim_location(self.loc_edit.text())
        if not txt or txt == self._auto_loc:
            return {}
        return {'text': txt, 'base': squash(self._auto_loc), **self._whole}

    def _callout_ref_w(self, ann: DefectAnnotation) -> float:
        """引線說明換算位置用的寬度：側面缺失的說明寫在平面圖，以橋寬換算。"""
        if side_note_on_plan(ann) and self._plan_model is not None:
            return float(getattr(self._plan_model, 'full_width_m', 0.0) or self._ref_w)
        return self._ref_w

    def _own_text(self, edit) -> str:
        """劣化類型／維修工法：仍是自動帶入的預設文字時不存，之後改種類或預設工法會跟著更新。"""
        return '' if edit in self._auto_filled else edit.text().strip()

    def sync_to_group(self) -> bool:
        return self.sync_group_cb.isChecked() and not self.sync_group_cb.isHidden()

    def result_annotation(self) -> DefectAnnotation:
        rtype = normalize_repair_type(self.kind_box.currentData())
        is_plan = self._orig.view == VIEW_PLAN
        loc_text, loc_auto = self._location_fields()
        out = replace(
            self._orig,
            target_no=self.no_edit.text().strip(),
            repair_type=rtype,
            unit=str(self.unit_box.currentData() or unit_of(rtype)),
            output_group=stored_group(self._orig.view, self.group_box.currentText()),
            location_text=loc_text,
            location_auto=loc_auto,
            callout_loc=self.whole_location() or {},
            deterioration=self._own_text(self.det_edit),
            method=self._own_text(self.meth_edit),
            wrap_left_m=round(self.wrap_l.value() / 100.0, 2) if (is_plan and self.wrap_l.isEnabled()) else 0.0,
            wrap_right_m=round(self.wrap_r.value() / 100.0, 2) if (is_plan and self.wrap_r.isEnabled()) else 0.0,
            note=self.note_edit.toPlainText().strip(),
            photo_refs=list(self._photo_refs),
            depth_m=round(self.depth_spin.value() / 100.0, 3),
        )
        pos = (str(self.leader_side_box.currentData() or ''), round(self.leader_dx_spin.value(), 2), round(self.leader_dy_spin.value(), 2))
        if pos != self._leader0:
            set_leader_pos(out, self._horiz, *pos)
        dim_h, dim_v = str(self.dim_h_box.currentData() or 'below'), str(self.dim_v_box.currentData() or 'left')
        if not self._horiz:
            out.dim_h_pos, out.dim_v_pos = dim_h, dim_v
        elif (dim_h, dim_v) != dims_pos(out, True):
            out.leader_h = {**out.leader_h, 'dim_h': dim_h, 'dim_v': dim_v}
        return out

    def _refresh_preview(self, *_):
        from ..core.cad_export import format_group_callout
        self._fill_auto_texts()
        ann = self.result_annotation()
        self._update_volume_label(ann)
        group = self._group_of(ann)
        if self.sync_group_cb.isChecked():          # 預覽即為同步後的結果
            group = [a if a.id == ann.id else replace(a, deterioration=ann.deterioration, method=ann.method, note=ann.note) for a in group]
        if self._whole:
            group = [replace(a, callout_loc=ann.callout_loc) for a in group]
        n = max(sum(1 for a in self._siblings if shares_callout(a, ann)) + 1, len(self._no_peers))
        self.sync_group_cb.setVisible(n > 1)
        if n > 1:
            self.sync_group_cb.setText(f'同步「編號、維修位置、劣化類型、維修工法、備註、輸出分組」至同引線群組（共 {n} 筆）')
        self.preview.setPlainText(format_group_callout(group, self._callout_ref_w(ann)))


__all__ = ['AnnotationNoteDialog', 'PRESET_GROUPS']

