"""橋台設計輸入表單：重力式（含半重力式）／短塊式／懸臂式，橋座寬下拉選單、外緣突出與支承選項。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..core.abutment import (
    ABUT_CANTILEVER, ABUT_STUB, ABUT_TYPES, LEDGE_H_CM, LEDGE_PROJ_CM, compute_abutment_model,
    default_abutment_spec, effective_abutment_af_spec, normalize_abutment_type, resolve_abutment_spec, seat_choices,
)
from ..core.pier import ANTI_FALL_KEYS, resolve_pier_spec
from ..core.section import SectionModel
from ..core.girder_specs import fmt_num
from .anti_fall_form import AntiFallForm
from .wheel_guard import WheelSafeCombo, install_wheel_guard


def _spin(lo: int, hi: int, step: int, suffix: str, tip: str) -> QSpinBox:
    sp = QSpinBox()
    sp.setRange(lo, hi)
    sp.setSingleStep(step)
    sp.setSuffix(suffix)
    sp.setToolTip(tip)
    sp.setMinimumWidth(84)
    return sp


class AbutmentEditor(QWidget):
    """橋台型式與尺寸設定；任何變更即發出 spec_changed(dict)。"""

    spec_changed = Signal(dict)
    view_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._sec = SectionModel()
        self._site_type = ''
        self._clearance_m: float | None = None
        self._has_af_hint = False
        self._spec: dict = {}
        self._pier_af: dict = {}
        self._has_pier = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        lbl = QLabel('橋台型式：')
        lbl.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.type_box = WheelSafeCombo()
        self.type_box.addItems(list(ABUT_TYPES))
        self.type_box.setToolTip('重力式（半重力式視為重力式）、短塊式、懸臂式')
        self.type_box.currentIndexChanged.connect(self._on_type_changed)
        self.view_btn = QPushButton('🏛 看橋台圖')
        self.view_btn.setToolTip('切換右側製圖區至「橋台立面圖」')
        self.view_btn.clicked.connect(self.view_requested)
        bar.addWidget(lbl)
        bar.addWidget(self.type_box, 1)
        bar.addWidget(self.view_btn)
        root.addLayout(bar)

        self.hint_lbl = QLabel('')
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet('color:#334155; font-size:9pt;')
        root.addWidget(self.hint_lbl)

        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(4)
        self.seat_lbl = QLabel('B2')
        self.seat_box = WheelSafeCombo()
        self.seat_box.setToolTip('放置主梁的橋座寬（含外緣突出距離）')
        self.seat_box.currentIndexChanged.connect(self._on_any_changed)
        self.backwall_lbl = QLabel('背牆寬')
        self.backwall_spin = _spin(15, 80, 5, ' cm', '背牆（胸牆）寬：重力式 30cm、懸臂式 B4')
        self.backwall_spin.valueChanged.connect(self._on_any_changed)
        self.clear_lbl = QLabel('梁下淨高')
        self.clear_spin = _spin(30, 3000, 10, ' cm', '梁下淨高自主梁底起算＝支承厚＋外緣突出高（若有）＋剩餘高度；預設帶入本期／前期梁下淨高')
        self.clear_spin.valueChanged.connect(self._on_any_changed)
        g.addWidget(self.seat_lbl, 0, 0)
        g.addWidget(self.seat_box, 0, 1)
        g.addWidget(self.backwall_lbl, 0, 2)
        g.addWidget(self.backwall_spin, 0, 3)
        g.addWidget(self.clear_lbl, 0, 4)
        g.addWidget(self.clear_spin, 0, 5)

        self.ledge_cb = QCheckBox('外緣突出')
        self.ledge_cb.setToolTip('橋座外緣突出（重力式 H2、懸臂式 HF4）；取消勾選則無突出')
        self.ledge_cb.toggled.connect(self._on_any_changed)
        self.ledge_h_spin = _spin(10, 150, 5, ' cm', '外緣突出高度（預設 40cm）')
        self.ledge_h_spin.valueChanged.connect(self._on_any_changed)
        self.ledge_p_lbl = QLabel('突出距離')
        self.ledge_p_spin = _spin(0, 50, 1, ' cm', '外緣突出距離（重力式預設 10cm、懸臂式 B1 預設 5cm），含在橋座寬內')
        self.ledge_p_spin.valueChanged.connect(self._on_any_changed)
        self.ledge_h_lbl = QLabel('高')
        g.addWidget(self.ledge_cb, 1, 0)
        g.addWidget(self.ledge_h_lbl, 1, 2)
        g.addWidget(self.ledge_h_spin, 1, 3)
        g.addWidget(self.ledge_p_lbl, 1, 4)
        g.addWidget(self.ledge_p_spin, 1, 5)

        self.bearing_cb = QCheckBox('H1 含支承')
        self.bearing_cb.setToolTip('T 梁／I 梁：背牆高 H1（HF5）＝梁高＋支承高；不勾選則只取梁高。板橋不含支承。')
        self.bearing_cb.toggled.connect(self._on_any_changed)
        self.bearing_spin = _spin(0, 60, 1, ' cm', '支承高度')
        self.bearing_spin.valueChanged.connect(self._on_any_changed)
        g.addWidget(self.bearing_cb, 2, 0)
        g.addWidget(QLabel('支承高'), 2, 2)
        g.addWidget(self.bearing_spin, 2, 3)

        # 截斷線：水平（地面下深度，可為負值＝地面上）／垂直（距橋座前緣，省略背填土側）
        self.brk_h_lbl = QLabel('水平截斷')
        self.brk_h_lbl.setToolTip('橋台下方以折斷線截斷的位置：地面下深度（cm）；負值＝在地面以上截斷')
        self.brk_h_spin = _spin(-500, 500, 10, ' cm', '水平截斷線：地面下深度（cm），負值＝地面以上')
        self.brk_h_spin.valueChanged.connect(self._on_any_changed)
        self.brk_v_cb = QCheckBox('垂直截斷')
        self.brk_v_cb.setToolTip('橋台側視圖在距橋座前緣指定距離處以折斷線截斷，省略背填土側的牆身')
        self.brk_v_cb.toggled.connect(self._on_any_changed)
        self.brk_v_spin = _spin(20, 1500, 10, ' cm', '垂直截斷線：距橋座前緣（往背填土方向，cm），不可切到背牆')
        self.brk_v_spin.valueChanged.connect(self._on_any_changed)
        self.dim_flip_cb = QCheckBox('尺寸左右翻轉')
        self.dim_flip_cb.setToolTip('橋台側視圖側面尺寸預設：梁下淨高（支承＋H2＋剩餘）在左、背牆高在右，皆放在構件外側；\n'
                                    '勾選後左右對調（出圖同步）')
        self.dim_flip_cb.toggled.connect(self._on_any_changed)
        for c in (1, 3, 5):
            g.setColumnStretch(c, 1)
        root.addLayout(g)
        brk = QHBoxLayout()
        brk.setSpacing(6)
        brk.addWidget(self.brk_h_lbl)
        brk.addWidget(self.brk_h_spin)
        brk.addSpacing(10)
        brk.addWidget(self.brk_v_cb)
        brk.addWidget(self.brk_v_spin)
        brk.addSpacing(10)
        brk.addWidget(self.dim_flip_cb)
        brk.addStretch(1)
        root.addLayout(brk)
        # 防落設施：版型與橋墩相同（位置＋寬高）
        self.af_form = AntiFallForm('橋座', '左、右以站在 A1 往 A2 看為準（A1、A2 橋台共用同一組設定；A1 橋台立面圖是由 A2 往 A1 看，左右相反）', self)
        self.af_form.changed.connect(self._on_af_changed)
        self.af_cb = self.af_form.af_cb
        root.addWidget(self.af_form)

        self.calc_lbl = QLabel('')
        self.calc_lbl.setWordWrap(True)
        self.calc_lbl.setStyleSheet('color:#0369a1; font-size:9pt;')
        root.addWidget(self.calc_lbl)
        install_wheel_guard(self)

    # ── 對外 ──
    def set_context_and_spec(self, sec: SectionModel, raw_spec, *, site_abut_type: str = '',
                             clearance_m: float | None = None, has_anti_fall_hint: bool = False):
        self._sec = sec
        self._site_type = site_abut_type or ''
        self._clearance_m = clearance_m
        self._has_af_hint = bool(has_anti_fall_hint)
        self._spec = resolve_abutment_spec(sec, raw_spec, site_abut_type=self._site_type,
                                           clearance_m=clearance_m, has_anti_fall_hint=self._has_af_hint)
        self._apply()

    def current_spec(self) -> dict:
        return dict(self._spec)

    def set_pier_af(self, pier_raw, has_pier: bool):
        """橋墩目前的防落設定：橋台尚未自訂位置時，表單顯示並沿用這組。"""
        self._pier_af, self._has_pier = resolve_pier_spec(self._sec, pier_raw), bool(has_pier)
        if 'inner_af_enabled' not in self._spec:
            self._load_af()

    # ── 內部 ──
    def _load_af(self):
        own = 'inner_af_enabled' in self._spec
        abut = compute_abutment_model(self._sec, self._spec)
        af = effective_abutment_af_spec(abut, self._pier_af or resolve_pier_spec(self._sec, None))
        self.af_form.load({**af, 'has_anti_fall': bool(self._spec.get('has_anti_fall'))}, self._sec)
        self.af_form.setVisible(not self._is_slab())          # 板橋不設防落（設定保留，改回梁橋即恢復）
        self._af_base = self.af_form.collect()
        self.af_form.set_source_note('' if own or not self._has_pier else '（位置與寬高目前同橋墩，修改後橋台獨立）')

    def _af_values(self) -> dict:
        """要寫入設定的防落欄位：自訂過才存位置與寬高，否則維持沿用橋墩。"""
        if 'inner_af_enabled' in self._spec:
            return self.af_form.collect()
        return {'has_anti_fall': self.af_cb.isChecked(), 'af_height_cm': self._spec.get('af_height_cm', '')}

    def _on_af_changed(self):
        if self._loading:
            return
        vals = self.af_form.collect()
        if 'inner_af_enabled' in self._spec or any(vals[k] != self._af_base[k] for k in ANTI_FALL_KEYS):
            self._spec.update(vals)              # 改過位置或寬高：橋台從此用自己的設定
            self.af_form.set_source_note('')
        self._on_any_changed()

    def _is_slab(self) -> bool:
        return self._sec.is_slab_like

    def _fill_seat_choices(self, t: str, value: int):
        self.seat_box.blockSignals(True)
        self.seat_box.clear()
        for c in seat_choices(t):
            self.seat_box.addItem(f'{c} cm', c)
        idx = self.seat_box.findData(int(value))
        self.seat_box.setCurrentIndex(idx if idx >= 0 else 0)
        self.seat_box.blockSignals(False)

    def _apply(self):
        self._loading = True
        try:
            sp = self._spec
            t = normalize_abutment_type(sp.get('abut_type'))
            self.type_box.setCurrentIndex(max(0, self.type_box.findText(t)))
            cant = t == ABUT_CANTILEVER
            stub = t == ABUT_STUB
            self.seat_lbl.setText('B2+B3' if cant else 'B2')
            self.seat_box.setToolTip('懸臂式放置主梁的 B2+B3：40～80cm，每 5cm' if cant
                                     else '放置主梁的 B2：40～100cm，每 10cm（含外緣突出距離）')
            self._fill_seat_choices(t, int(sp.get('seat_cm') or 60))
            self.backwall_lbl.setText('B4' if cant else '背牆寬')
            self.backwall_spin.setValue(int(round(float(sp.get('backwall_cm') or 30))))
            self.clear_spin.setValue(int(round(float(sp.get('clearance_m') or 3.0) * 100)))
            for w in (self.ledge_cb, self.ledge_h_spin, self.ledge_p_spin, self.ledge_h_lbl, self.ledge_p_lbl):
                w.setVisible(not stub)
            self.ledge_cb.setText('外緣突出 HF4' if cant else '外緣突出 H2')
            self.ledge_p_lbl.setText('B1' if cant else '突出距離')
            on = bool(sp.get('ledge_on', True))
            self.ledge_cb.setChecked(on)
            self.ledge_h_spin.setValue(int(round(float(sp.get('ledge_h_cm') or LEDGE_H_CM))))
            self.ledge_p_spin.setValue(int(round(float(sp.get('ledge_proj_cm') or LEDGE_PROJ_CM.get(t, 10)))))
            self.ledge_h_spin.setEnabled(on)
            self.ledge_p_spin.setEnabled(on)
            slab = self._is_slab()
            self.bearing_cb.setText('HF5 含支承' if cant else 'H1 含支承')
            self.bearing_cb.setChecked(bool(sp.get('include_bearing', True)) and not slab)
            self.bearing_cb.setEnabled(not slab)
            self.bearing_spin.setValue(int(round(float(sp.get('bearing_cm') or 0))))
            self.bearing_spin.setEnabled(not slab)
            self._load_af()
            m0 = compute_abutment_model(self._sec, sp)
            self.brk_h_spin.setValue(int(round(m0.break_h * 100)))
            self.brk_v_cb.setChecked(bool(sp.get('break_v_on', False)))
            self.brk_v_spin.setValue(int(round(m0.break_v_x * 100)))
            self.brk_v_spin.setEnabled(self.brk_v_cb.isChecked())
            self.dim_flip_cb.setChecked(bool(sp.get('dim_flip', False)))
            hint = '重力式（半重力式視為重力式）' if t not in (ABUT_STUB, ABUT_CANTILEVER) else t
            if self._site_type:
                hint += f'｜系統基本資料橋台型式：{self._site_type}'
            self.hint_lbl.setText(hint)
            self._refresh_calc()
        finally:
            self._loading = False

    def _refresh_calc(self):
        m = compute_abutment_model(self._sec, self._spec)
        if m.is_slab:
            top = f'{m.top_label}＝板厚 {fmt_num(m.girder_depth * 100, 1)}（不含支承）'
        else:
            top = f'{m.top_label}＝梁高 {fmt_num(m.girder_depth * 100, 1)}' + (
                f'＋支承 {fmt_num(m.bearing_h * 100, 1)}' if m.include_bearing else '（不含支承）')
            top += f'＝{fmt_num(m.top_h * 100, 1)} cm'
        # 梁下淨高自主梁底起算＝支承＋H2（外緣突出）＋剩餘高度
        parts = [f'支承 {fmt_num(m.bearing_h * 100, 1)}'] if m.bearing_h > 0 else []
        if m.ledge_on:
            parts.append(f'{m.ledge_label} {fmt_num(m.ledge_h * 100, 1)}')
        parts.append(f'剩餘 {fmt_num(m.remaining_h * 100, 1)}')
        alloc = f'梁下淨高 {fmt_num(m.clearance * 100, 1)}＝{"＋".join(parts)} cm'
        txt = f'{top}｜{alloc}'
        if m.warnings:
            txt += '\n⚠ ' + '；'.join(m.warnings)
        self.calc_lbl.setText(txt)

    def _collect(self) -> dict:
        t = normalize_abutment_type(self.type_box.currentText())
        return {
            'v': 1,
            'abut_type': t,
            'seat_cm': int(self.seat_box.currentData() or 60),
            'backwall_cm': self.backwall_spin.value(),
            'ledge_on': bool(self.ledge_cb.isChecked()) and t != ABUT_STUB,
            'ledge_h_cm': self.ledge_h_spin.value(),
            'ledge_proj_cm': self.ledge_p_spin.value(),
            'include_bearing': bool(self.bearing_cb.isChecked()),
            'bearing_cm': self.bearing_spin.value(),
            'clearance_m': round(self.clear_spin.value() / 100.0, 2),
            **self._af_values(),
            'break_h_cm': self.brk_h_spin.value(),
            'break_v_on': bool(self.brk_v_cb.isChecked()),
            'break_v_cm': self.brk_v_spin.value(),
            'dim_flip': bool(self.dim_flip_cb.isChecked()),
        }

    def _on_any_changed(self, *_):
        if self._loading:
            return
        self._spec = self._collect()
        self.ledge_h_spin.setEnabled(self.ledge_cb.isChecked())
        self.ledge_p_spin.setEnabled(self.ledge_cb.isChecked())
        self.brk_v_spin.setEnabled(self.brk_v_cb.isChecked())
        self._refresh_calc()
        self.spec_changed.emit(dict(self._spec))

    def _on_type_changed(self, _idx: int):
        if self._loading:
            return
        t = normalize_abutment_type(self.type_box.currentText())
        cur = self._collect()
        fresh = default_abutment_spec(self._sec, site_abut_type=t, clearance_m=cur['clearance_m'],
                                      has_anti_fall_hint=cur['has_anti_fall'])
        for k in ('include_bearing', 'bearing_cm', 'ledge_h_cm', 'break_h_cm', 'break_v_on', 'dim_flip'):
            fresh[k] = cur[k]
        fresh.update(self._af_values())
        fresh['seat_cm'] = cur['seat_cm']
        self._spec = resolve_abutment_spec(self._sec, fresh, site_abut_type=t, clearance_m=cur['clearance_m'])
        self._apply()
        self.spec_changed.emit(dict(self._spec))
