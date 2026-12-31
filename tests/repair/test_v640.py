"""v6.40：防落側面長度可調、自橋座／橋面外緣起算，懸臂端防落在側視圖為實線，板橋不設防落。"""
from __future__ import annotations

import json

import pytest

from .test_v550 import OWN, VALS, _panel

from bridgerepair.core import abutment as ab
from bridgerepair.core import cad_export, section
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.pier import compute_pier_model, side_anti_fall

LONG = {**OWN, 'left_cant_af_enabled': True, 'left_cant_af_width_m': 0.35, 'left_cant_af_length_m': 0.25, 'right_cant_af_length_m': 0.5}
SLAB = {'girder_type': '實心版梁', 'girder_height': '', 'girder_width': '', 'girder_count': '', 'inner_slab_width': '', 'cantilever_width': '',
        'deck': '0.6'}


def test_cantilever_blocks_start_at_outer_edges():
    sec = section.compute_section_model(VALS)
    for blocks in (compute_pier_model(sec, LONG, span_count=2).anti_fall_blocks,
                   ab.abutment_anti_fall(sec, ab.compute_abutment_model(sec, LONG), None)[0]):
        left, right = blocks
        assert (left.x_left, left.x_right, left.length) == pytest.approx((0.0, 0.35, 0.25))
        assert (right.x_left, right.x_right, right.length) == pytest.approx((8.75, 9.0, 0.5))
    wide = compute_pier_model(sec, {**LONG, 'left_cant_af_width_m': 1.2}, span_count=2)
    assert wide.anti_fall_blocks[0].x_right == pytest.approx(0.7) and any('淨距' in w for w in wide.warnings)      # 畫到主梁為止


def test_side_view_length_and_line_style():
    sec = section.compute_section_model(VALS)
    abut = ab.compute_abutment_model(sec, {**LONG, 'seat_cm': 60})
    rect = lambda spec, m=abut: ab.abutment_side_af_rect(m, compute_pier_model(sec, spec, span_count=2).anti_fall_blocks, -1.0)
    x, _y, w, h, hidden = rect({**LONG, 'inner_af_enabled': True})
    assert (x, w, h, hidden) == (0.0, 0.5, 0.4, False)                       # B2 外緣起算；有懸臂端防落＝實線
    inner = {**LONG, 'inner_af_enabled': True, 'left_cant_af_enabled': False, 'right_cant_af_enabled': False, 'inner_af_length_m': 0.45}
    assert rect(inner)[2:] == (0.45, 0.4, True)                              # 只有梁間＝虛線
    short = ab.compute_abutment_model(sec, {**LONG, 'seat_cm': 40})
    assert rect(LONG, short)[2] == 0.4 and any('側面長' in w for w in short.warnings)
    old = {k: v for k, v in OWN.items()}                                      # 舊設定沒有側長
    assert side_anti_fall(compute_pier_model(sec, old, span_count=2).anti_fall_blocks)[0] == 0.35


def test_form_saves_length_for_pier_and_abutment(tmp_path):
    panel = _panel(tmp_path, abutment_data=json.dumps(OWN), pier_data=json.dumps(OWN))
    for ed, key in ((panel._abut_editor, 'abutment_data'), (panel._pier_editor, 'pier_data')):
        assert ed.af_form.rc_af_l_edit.text() == '0.35'
        ed.af_form.rc_af_l_edit.setText('0.55')
        assert json.loads(panel._text_of_key(key))['right_cant_af_length_m'] == 0.55
    for cv in (panel.basic_preview.abut_canvas, panel.basic_preview.pier_side_canvas):
        cv.resize(900, 600)
        assert not cv.grab().isNull()


def test_slab_bridge_has_no_anti_fall_but_keeps_setting(tmp_path):
    sec = section.compute_section_model({**VALS, **SLAB})
    assert sec.is_slab_like
    abut = ab.compute_abutment_model(sec, LONG)
    assert not abut.has_anti_fall and ab.abutment_anti_fall(sec, abut, LONG) == ([], 0.0)
    assert not compute_pier_model(sec, LONG, span_count=2).anti_fall_blocks
    panel = _panel(tmp_path, abutment_data=json.dumps(LONG), pier_data=json.dumps(LONG), **SLAB)
    assert panel._abut_editor.af_form.isHidden() and panel._pier_editor.af_form.isHidden()
    panel._abut_editor.clear_spin.setValue(250)
    saved = json.loads(panel._text_of_key('abutment_data'))
    assert saved['has_anti_fall'] is True and saved['right_cant_af_enabled'] is True          # 改回梁橋即恢復
    beam = _panel(tmp_path, abutment_data=json.dumps(LONG))
    assert not beam._abut_editor.af_form.isHidden()


@pytest.mark.parametrize('cant', (True, False))
def test_dxf_side_view_matches(cant):
    spec = LONG if cant else {**LONG, 'inner_af_enabled': True, 'left_cant_af_enabled': False, 'right_cant_af_enabled': False,
                              'inner_af_length_m': 0.5, 'inner_af_height_m': 0.35}
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=15, span_count=2, scale=100)
    lay.blocks = [sl.LayoutBlock(id='a', kind=sl.BLOCK_ABUT_ELEV, label='t', x=5, y=10, ref=1)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', {**VALS, 'abutment_data': json.dumps({**spec, 'seat_cm': 60})}, scale=100,
                                              annotations=[], layout_plan=lay)
    want = (0.5 * sl.DETAIL_MAG, (0.4 if cant else 0.35) * sl.DETAIL_MAG)
    hit = []
    for e in doc.modelspace().query('LWPOLYLINE'):
        xs, ys = zip(*e.get_points('xy'))
        if abs(max(xs) - min(xs) - want[0]) < 1e-6 and abs(max(ys) - min(ys) - want[1]) < 1e-6:
            hit.append(e.dxf.linetype)
    assert len(hit) == 1 and (hit[0] == 'DASHED') is (not cant)


INNER = {**LONG, 'inner_af_enabled': True, 'inner_af_height_m': 0.33, 'inner_af_length_m': 0.27,
         'left_cant_af_enabled': False, 'right_cant_af_enabled': False}
LEFT = {**INNER, 'left_cant_af_enabled': True, 'left_cant_af_height_m': 0.33, 'left_cant_af_length_m': 0.27}


@pytest.mark.parametrize('spec,kind,code,dashed', [
    (LEFT, sl.BLOCK_SIDE_LEFT, '', False), (LEFT, sl.BLOCK_SIDE_RIGHT, '', True), (INNER, sl.BLOCK_SIDE_LEFT, '', True),
    (LEFT, sl.BLOCK_SIDE_LEFT, '1G1', False), (LEFT, sl.BLOCK_SIDE_LEFT, '1G2', True)])
def test_span_side_view_dxf_draws_anti_fall_at_both_supports(spec, kind, code, dashed):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=15, span_count=2, scale=100)
    lay.blocks = [sl.LayoutBlock(id='a', kind=kind, label='t', x=5, y=10, ref=1, group=code)]
    vals = {**VALS, 'abutment_data': json.dumps({**spec, 'seat_cm': 60}), 'pier_data': json.dumps(spec)}
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', vals, scale=100, annotations=[], layout_plan=lay)
    hit = []
    for e in [*doc.modelspace(), *(x for b in doc.blocks if not b.name.startswith('*') for x in b)]:
        if e.dxftype() == 'LWPOLYLINE':
            xs, ys = zip(*e.get_points('xy'))
            if abs(max(xs) - min(xs) - 0.27) < 1e-6 and abs(max(ys) - min(ys) - 0.33) < 1e-6:
                hit.append((round(min(xs), 3), e.dxf.linetype == 'DASHED'))
    assert len(hit) == 2 and {d for _x, d in hit} == {dashed}                  # A1 橋台與 P1 橋墩各一


def test_span_side_canvas_draws_anti_fall(tmp_path):
    from bridgerepair.ui.canvas_common import _AF_FILL
    for spec, seen in ((LEFT, True), ({**LEFT, 'has_anti_fall': False}, False)):
        panel = _panel(tmp_path, abutment_data=json.dumps(spec), pier_data=json.dumps(spec))
        cv = panel.section_diagram.side_canvas
        for spans in ([], [15, 15]):
            cv.set_full_bridge_spans(spans)
            cv.resize(1000, 400)
            img = cv.grab().toImage()
            found = any(img.pixelColor(x, y) == _AF_FILL for y in range(0, img.height(), 2) for x in range(0, img.width(), 2))
            assert found is seen
