"""缺失標註備註視窗（在圖面上連點兩下開啟）。

依個人出圖習慣編寫引線說明：No.／維修位置／劣化類型／維修工法／數量算式；可從劣化照片標題或
最新期劣化帶入維修位置與劣化類型，並設定輸出分組（同一張圖可依分組重複出圖）、90° 轉折側面高度
與尺寸線位置。下方即時預覽引線說明文字。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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

from ..core.annotations import (
    DEFAULT_TEXTS,
    REPAIR_TYPES,
    VIEW_PLAN,
    DefectAnnotation,
    callout_group_key,
    normalize_repair_type,
    parse_photo_caption,
    unit_of,
)

PRESET_GROUPS = ('橋面板', '主梁', '橫隔梁', '護欄', '橋墩', '橋台', '支承', '伸縮縫')


class AnnotationNoteDialog(QDialog):
    """編輯單筆缺失標註的引線說明；accept 後以 result_annotation() 取回修改後的標註。"""

    def __init__(self, ann: DefectAnnotation, *, siblings: list[DefectAnnotation] | None = None,
                 ref_width_m: float = 8.5, photos: list[dict] | None = None, targets: list[dict] | None = None,
                 groups: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'缺失備註 — {ann.target_no or ann.id}')
        self.resize(560, 520)
        self._orig = ann
        self._siblings = [a for a in (siblings or []) if a.id != ann.id]
        self._ref_w = float(ref_width_m or 8.5)
        self._photos = list(photos or [])
        self._targets = list(targets or [])

        lay = QVBoxLayout(self)
        tip = QLabel('連點兩下標註即可開啟；同編號或已合併引線群組的缺失會共用一則引線說明。')
        tip.setStyleSheet('color:#475569;')
        tip.setWordWrap(True)
        lay.addWidget(tip)

        # 從劣化照片／劣化紀錄帶入
        src_row = QHBoxLayout()
        self.src_box = QComboBox()
        self.src_box.addItem('（從劣化照片或最新期劣化帶入維修位置與劣化類型）', None)
        for ph in self._photos:
            cap = str(ph.get('caption') or ph.get('filename') or '').replace('%%U', '')
            if cap:
                self.src_box.addItem(f'📷 {cap}', ('photo', cap))
        for t in self._targets:
            self.src_box.addItem(f'📋 {t.get("label") or t.get("deterioration")}', ('target', t))
        self.src_btn = QPushButton('帶入')
        self.src_btn.clicked.connect(self._apply_source)
        src_row.addWidget(self.src_box, 1)
        src_row.addWidget(self.src_btn)
        lay.addLayout(src_row)

        form = QFormLayout()
        self.no_edit = QLineEdit(ann.target_no)
        self.no_edit.setPlaceholderText('No.1')
        form.addRow('編號 No.', self.no_edit)

        self.kind_box = QComboBox()
        for rtype, (_u, short) in REPAIR_TYPES.items():
            self.kind_box.addItem(short, rtype)
        self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(normalize_repair_type(ann.repair_type))))
        form.addRow('種類', self.kind_box)

        self.group_box = QComboBox()
        self.group_box.setEditable(True)
        self.group_box.addItem('')
        for g in list(dict.fromkeys(list(groups or []) + list(PRESET_GROUPS))):
            self.group_box.addItem(g)
        self.group_box.setCurrentText(ann.output_group)
        self.group_box.setToolTip('輸出分組：空白＝畫在預設圖面；填入分組名稱（例 橋面板、橫隔梁）後，出圖排版的圖面清單會多出\n'
                                  '「橋面板修復平面示意圖」等可另外插入的同一張圖，只畫該分組的缺失。相同名稱＝合併輸出，不同名稱＝分開輸出')
        form.addRow('輸出分組', self.group_box)

        self.loc_edit = QLineEdit(ann.location_text)
        self.loc_edit.setPlaceholderText(ann.component_code or '例 S1、S2橋面板-中間')
        form.addRow('維修位置', self.loc_edit)
        self.det_edit = QLineEdit(ann.deterioration)
        self.meth_edit = QLineEdit(ann.method)
        form.addRow('劣化類型', self.det_edit)
        form.addRow('維修工法', self.meth_edit)

        # 90° 轉折（平面圖：主梁側面 H、懸臂端面 h）
        self.wrap_row = QWidget()
        wr = QHBoxLayout(self.wrap_row)
        wr.setContentsMargins(0, 0, 0, 0)
        self.wrap_l = self._cm_spin(ann.wrap_left_m)
        self.wrap_r = self._cm_spin(ann.wrap_right_m)
        wr.addWidget(QLabel('左側面'))
        wr.addWidget(self.wrap_l)
        wr.addWidget(QLabel('右側面'))
        wr.addWidget(self.wrap_r)
        wr.addStretch(1)
        self.wrap_row.setToolTip('修補範圍轉折到側面（例 主梁底＋兩側 H、懸臂板底＋端面 h）；面積＝(寬＋左＋右)×長，'
                                 '左／右側視圖同步畫出側面範圍')
        form.addRow('90° 轉折', self.wrap_row)
        self.wrap_row.setEnabled(ann.view == VIEW_PLAN)

        dim_row = QWidget()
        dr = QHBoxLayout(dim_row)
        dr.setContentsMargins(0, 0, 0, 0)
        self.dim_h_box = QComboBox()
        self.dim_h_box.addItem('水平尺寸在下方', 'below')
        self.dim_h_box.addItem('水平尺寸在上方', 'above')
        self.dim_h_box.setCurrentIndex(1 if ann.dim_h_pos == 'above' else 0)
        self.dim_v_box = QComboBox()
        self.dim_v_box.addItem('垂直尺寸在左側', 'left')
        self.dim_v_box.addItem('垂直尺寸在右側', 'right')
        self.dim_v_box.setCurrentIndex(1 if ann.dim_v_pos == 'right' else 0)
        dr.addWidget(self.dim_h_box)
        dr.addWidget(self.dim_v_box)
        dr.addStretch(1)
        form.addRow('尺寸線位置', dim_row)

        self.note_edit = QPlainTextEdit(ann.note)
        self.note_edit.setFixedHeight(52)
        form.addRow('備註', self.note_edit)
        lay.addLayout(form)

        # 同引線群組同步選項（避免修改第 2 筆時被第 1 筆的舊劣化／工法蓋掉）
        self.sync_group_cb = QCheckBox('同步「劣化類型、維修工法、輸出分組」至同引線群組的其他標註')
        self.sync_group_cb.setChecked(True)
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

        for w in (self.no_edit, self.loc_edit, self.det_edit, self.meth_edit):
            w.textChanged.connect(self._refresh_preview)
        self.note_edit.textChanged.connect(self._refresh_preview)
        for sp in (self.wrap_l, self.wrap_r):
            sp.valueChanged.connect(self._refresh_preview)
        self.kind_box.currentIndexChanged.connect(self._on_kind_changed)
        self.group_box.currentTextChanged.connect(self._refresh_preview)
        self._on_kind_changed()

    @staticmethod
    def _cm_spin(val_m: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(0.0, 300.0)
        sp.setDecimals(0)
        sp.setSingleStep(5)
        sp.setSuffix(' cm')
        sp.setValue(round(float(val_m or 0.0) * 100))
        return sp

    def _on_kind_changed(self, *_):
        det, meth = DEFAULT_TEXTS.get(normalize_repair_type(self.kind_box.currentData()), ('', ''))
        self.det_edit.setPlaceholderText(det or '劣化類型')
        self.meth_edit.setPlaceholderText(meth or '維修工法')
        self._refresh_preview()

    def _apply_source(self):
        data = self.src_box.currentData()
        if not data:
            return
        kind, val = data
        if kind == 'photo':
            info = parse_photo_caption(val)
            if info['target_no'] and not self.no_edit.text().strip():
                self.no_edit.setText(info['target_no'])
            if info['location']:
                self.loc_edit.setText(info['location'])
            if info['deterioration']:
                self.det_edit.setText(info['deterioration'])
        else:
            t = val
            loc = f'{t.get("code") or ""}{t.get("component") or ""}'.strip()
            if loc:
                self.loc_edit.setText(loc)
            if t.get('deterioration'):
                self.det_edit.setText(str(t['deterioration']))
            if t.get('method'):
                self.meth_edit.setText(str(t['method']))
            rt = t.get('repair_type')
            if rt:
                self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(rt)))

    def sync_to_group(self) -> bool:
        return self.sync_group_cb.isChecked() and not self.sync_group_cb.isHidden()

    def result_annotation(self) -> DefectAnnotation:
        rtype = normalize_repair_type(self.kind_box.currentData())
        is_plan = self._orig.view == VIEW_PLAN
        return replace(
            self._orig,
            target_no=self.no_edit.text().strip(),
            repair_type=rtype,
            unit=unit_of(rtype),
            output_group=self.group_box.currentText().strip(),
            location_text=self.loc_edit.text().strip(),
            deterioration=self.det_edit.text().strip(),
            method=self.meth_edit.text().strip(),
            wrap_left_m=round(self.wrap_l.value() / 100.0, 2) if is_plan else 0.0,
            wrap_right_m=round(self.wrap_r.value() / 100.0, 2) if is_plan else 0.0,
            dim_h_pos=str(self.dim_h_box.currentData() or 'below'),
            dim_v_pos=str(self.dim_v_box.currentData() or 'left'),
            note=self.note_edit.toPlainText().strip(),
        )

    def _refresh_preview(self, *_):
        from ..core.cad_export import format_group_callout
        ann = self.result_annotation()
        key = callout_group_key(ann)
        peers = [
            a for a in self._siblings
            if callout_group_key(a) == key and a.view == ann.view and a.span_index == ann.span_index
        ]
        self.sync_group_cb.setVisible(bool(peers))
        if peers:
            self.sync_group_cb.setText(f'同步「劣化類型、維修工法、輸出分組」至同引線群組（共 {len(peers) + 1} 筆）')
        group = [ann] + peers
        self.preview.setPlainText(format_group_callout(group, self._ref_w))


__all__ = ['AnnotationNoteDialog', 'PRESET_GROUPS']

