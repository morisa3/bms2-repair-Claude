"""v5.50：橋台防落可選位置（與橋墩同版型）、基本資料的橋台立面圖與側視圖。"""
from __future__ import annotations

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication

from bridgerepair.core import abutment as ab, cad_export, repair_list, section
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.workspace import BridgeData

VALS = {'spans': '2', 'length': '30', 'distribution': '2@15', 'full_width': '9.0', 'width_min': '8.0', 'girder_type': 'T型梁',
        'girder_material': '鋼筋混凝土', 'girder_count': '4', 'girder_height': '1.5', 'girder_width': '0.4',
        'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2', 'height_now': '3.0'}
PIER = {'has_anti_fall': True, 'left_cant_af_enabled': True, 'inner_af_height_m': 0.3}
OWN = {'has_anti_fall': True, 'inner_af_enabled': False, 'inner_af_width_m': '', 'inner_af_height_m': 0.4,
       'left_cant_af_enabled': False, 'left_cant_af_width_m': 0.3, 'left_cant_af_height_m': 0.4,
       'right_cant_af_enabled': True, 'right_cant_af_width_m': 0.25, 'right_cant_af_height_m': 0.35}


def _panel(tmp_path, **extra):
    QApplication.instance() or QApplication([])
    from bridgerepair.ui.overview_panel import OverviewPanel
    vals = {**VALS, **extra}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試橋', '1', '', vals, True, heads,
                                {i + 1: v for i, v in enumerate(vals.values())})
    panel = OverviewPanel()
    panel.show_bridge_detail(row, BridgeData(tmp_path))
    return panel


def test_blocks_inherit_pier_until_abutment_has_its_own():
    sec = section.compute_section_model(VALS)
    old = ab.compute_abutment_model(sec, {'has_anti_fall': True})
    assert [b.position for b in ab.abutment_anti_fall(sec, old, PIER)[0]] == ['inner'] * 3 + ['left_cant']
    own = ab.compute_abutment_model(sec, OWN)
    blocks, h = ab.abutment_anti_fall(sec, own, PIER)
    assert [(b.position, b.width) for b in blocks] == [('right_cant', 0.25)] and h == 0.35
    none = ab.compute_abutment_model(sec, {**OWN, 'right_cant_af_enabled': False})
    assert ab.abutment_anti_fall(sec, none, PIER) == ([], 0.0)                  # 沒選位置：側視圖也不畫
    assert ab.abutment_anti_fall(sec, ab.compute_abutment_model(sec, {**OWN, 'has_anti_fall': False}), PIER)[0] == []


def test_abutment_form_same_as_pier_and_becomes_independent(tmp_path):
    panel = _panel(tmp_path, pier_data=json.dumps(PIER), abutment_data=json.dumps({'has_anti_fall': True, 'af_height_cm': 55}))
    ed, form = panel._abut_editor, panel._abut_editor.af_form
    assert type(form) is type(panel._pier_editor.af_form)
    assert form.lc_af_cb.isChecked() and form.inner_af_h_edit.text() == '0.55' and '同橋墩' in form.source_lbl.text()
    saved = lambda: json.loads(panel._text_of_key('abutment_data'))
    # 改橋座寬不影響沿用；橋墩改了橋台跟著變
    ed.seat_box.setCurrentIndex(ed.seat_box.findData(80))
    assert 'inner_af_enabled' not in saved() and saved()['af_height_cm'] == 55
    panel._pier_editor.rc_af_cb.setChecked(True)
    assert form.rc_af_cb.isChecked()
    # 橋台自己改位置後獨立
    form.lc_af_cb.setChecked(False)
    assert saved()['left_cant_af_enabled'] is False and form.source_lbl.text() == ''
    panel._pier_editor.rc_af_cb.setChecked(False)
    assert form.rc_af_cb.isChecked() and saved()['right_cant_af_enabled'] is True
    ed.type_box.setCurrentText('懸臂式')                                          # 換型式保留防落位置
    assert saved()['right_cant_af_enabled'] is True and saved()['left_cant_af_enabled'] is False


def test_basic_preview_has_abutment_elevation_and_side(tmp_path):
    panel = _panel(tmp_path, abutment_data=json.dumps(OWN))
    panel.set_workspace_mode('basic')
    bp = panel.basic_preview
    assert [bp.tabs.tabText(i)[-5:] for i in (bp.TAB_ABUT, bp.TAB_ABUT_SIDE)] == ['橋台立面圖', '橋台側視圖']
    panel._open_abut_diagram_tab()
    cv, sd = bp.abut_elev_canvas, panel.section_diagram.bridge_canvas
    assert bp.tabs.currentIndex() == bp.TAB_ABUT and cv.abutment_shown() and cv.is_mirrored
    fw = 9.0
    a1 = cv._view_af_blocks()[0]
    assert a1.center_x < fw / 2 and a1 == sd._view_af_blocks()[0]                 # A1 由 A2 往 A1 看：右側畫在左邊
    assert cv.view_model().flat_girders_cad()[0]['label'] == '1G4'
    bp.abut_end_box.setCurrentIndex(1)
    assert cv._view_af_blocks()[0].center_x > fw / 2 and cv.view_model().flat_girders_cad()[0]['label'] == '2G1'
    bp.grab()
    assert bp.abut_canvas._diaph_h == cv._diaph_h > 0                             # 兩張圖的端橫隔梁同高
    bp.show_tab(bp.TAB_ABUT_SIDE)
    panel._abut_editor.clear_spin.setValue(250)
    assert bp.tabs.currentIndex() == bp.TAB_ABUT_SIDE                             # 看側視圖時調尺寸不跳走


def test_girder_side_tab_stays_visible_for_single_span(tmp_path):
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE, TAB_PIER
    panel = _panel(tmp_path, spans='1', length='15', distribution='1@15')
    panel.set_workspace_mode('draw')
    tabs = panel.section_diagram.diagram_tabs
    assert tabs.isTabVisible(TAB_GIRDER_SIDE) and not tabs.isTabVisible(TAB_PIER)


def test_dxf_draws_only_selected_positions():
    def boxes(spec, no):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=15, span_count=2, scale=100)
        lay.blocks = [sl.LayoutBlock(id='a', kind=sl.BLOCK_SECTION_ABUT, label='t', x=5, y=10, ref=no)]
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', {**VALS, 'pier_data': json.dumps(PIER), 'abutment_data': json.dumps(spec)},
                                                  scale=100, annotations=[], layout_plan=lay)
        ents = [e for e in doc.modelspace()] + [e for b in doc.blocks if not b.name.startswith('*') for e in b]
        out = []
        for e in ents:
            if e.dxftype() == 'LWPOLYLINE':
                xs, ys = zip(*e.get_points('xy'))
                if abs(max(ys) - min(ys) - 0.35) < 1e-6 and abs(max(xs) - min(xs) - 0.25) < 1e-6:
                    out.append(min(xs))
        return out
    assert len(boxes(OWN, 1)) == 1 and len(boxes(OWN, 2)) == 1
    assert boxes(OWN, 1)[0] < boxes(OWN, 2)[0]
    assert boxes({**OWN, 'right_cant_af_enabled': False}, 2) == []
