"""v5.10：平面圖水流標註與轉向各圖獨立（圖層×跨別），畫布、存檔與 DXF 一致。"""
from __future__ import annotations

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication

from bridgerepair.core import annotations as an
from bridgerepair.core import flow
from bridgerepair.core import cad_export, folders, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model
from bridgerepair.ui.section_diagram import SectionDiagramWidget

BRIDGE = {'spans': '3', 'length': '60', 'distribution': '3@20', 'full_width': '9', 'width_min': '8', 'girder_type': 'T型梁', 'girder_count': '4',
          'girder_height': '1.7', 'girder_width': '0.4', 'cantilever_width': '0.9', 'deck': '0.2', 'railing': '0.85'}


@pytest.fixture
def sd():
    app = QApplication.instance() or QApplication([])
    w = SectionDiagramWidget()
    sec = compute_section_model(BRIDGE)

    def set_span(i):
        w.set_plan_model(compute_deck_plan_model(sec, None, span_index=i, span_count=3, span_lengths=[20.0] * 3), [20.0] * 3)
    w.set_model(sec)
    w.span_index_changed.connect(set_span)
    set_span(1)
    w.show_tab(0)
    yield w
    w.close()
    app.processEvents()


def _show(sd, span, layer):
    sd.span_box.setCurrentIndex(sd.span_box.findData(span))
    sd.plan_layer_box.setCurrentIndex(sd.plan_layer_box.findData(layer))


def _pick(sd, fd):
    sd.flow_dir_box.setCurrentIndex(sd.flow_dir_box.findData(fd))


ALL = [(s, l) for s in (0, 1, 2, 3) for l in ('upper', 'lower', 'lower:主梁', 'lower:橫隔梁', 'lower:橋面板')]


def _shown(sd):
    out = {}
    for s, l in ALL:
        _show(sd, s, l)
        assert sd.flow_dir_box.currentData() == sd.plan_canvas._flow_dir
        if sd.plan_canvas._flow_dir:
            out[(s, l)] = sd.plan_canvas._flow_dir
    return out


def test_each_plan_keeps_its_own_flow(sd, tmp_path):
    for layer in ('upper', 'lower'):
        _show(sd, 0, layer)
        _pick(sd, flow.FLOW_L2R)
        assert _shown(sd) == {(0, layer): flow.FLOW_L2R}
        _show(sd, 0, layer)
        _pick(sd, flow.FLOW_NONE)
        assert _shown(sd) == {}
    _show(sd, 0, 'upper')
    _pick(sd, flow.FLOW_L2R)
    sd._on_plan_flow_dragged(0.1, -0.2)
    _show(sd, 2, 'lower:主梁')
    assert sd.flow_dir_box.findData(flow.FLOW_R2L) < 0               # 8.80：方向與其他圖面一致
    _pick(sd, flow.FLOW_L2R)
    assert sd.plan_canvas.flow_offset_rel() == (0.0, 0.0)          # 拖曳位置也不互相影響
    want = {(0, 'upper'): flow.FLOW_L2R, (2, 'lower:主梁'): flow.FLOW_L2R}
    assert _shown(sd) == want
    # 存檔後重開：平面圖不變，橋墩／側視圖不會跟著出現水流
    folder = folders.ensure(tmp_path / '01.橋')
    an.save_annotations(folder, [], flow_direction=sd.flow_direction(), flow_direction_upper=sd.flow_direction_upper(),
                        flow_direction_lower=sd.flow_direction_lower(), diagram_state=sd.diagram_state())
    ex = an.load_annotations_extras(folder)
    sd.set_annotations([], flow_direction='', flow_offset_rel=(0.0, 0.0), diagram_state={})
    assert _shown(sd) == {}
    sd.set_annotations([], diagram_state=ex['diagram_state'], **{k: ex[k] for k in (
        'flow_direction', 'flow_direction_upper', 'flow_direction_lower', 'flow_offset_rel')})
    assert _shown(sd) == want and sd.pier_canvas._flow_dir == '' and sd.side_canvas._flow_dir == ''
    _show(sd, 0, 'upper')
    assert sd.plan_canvas.flow_offset_rel() == (0.1, -0.2)


def test_legacy_file_keeps_showing_until_changed(sd):
    sd.set_annotations([], flow_direction='', flow_direction_upper='', flow_direction_lower=flow.FLOW_L2R,
                       flow_offset_rel=(0.1, 0.0), diagram_state={})
    assert len(_shown(sd)) == 16
    _show(sd, 0, 'lower')
    _pick(sd, flow.FLOW_NONE)
    shown = _shown(sd)
    assert len(shown) == 15 and (0, 'lower') not in shown


@pytest.mark.parametrize('rot', [0, 90])
def test_dxf_flow_per_plan(rot):
    flows = {flow.plan_flow_key(True, '', 0): {'dir': flow.FLOW_L2R}, flow.plan_flow_key(False, an.PART_GIRDER, 2): {'dir': flow.FLOW_L2R}}

    def count(kind, ref=0, group=''):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
        for b in lay.blocks:
            b.visible = False
        lay.blocks = [b for b in lay.blocks if b.kind != kind]
        lay.blocks.append(sl.LayoutBlock(id='t', kind=kind, label='t', x=5, y=5, ref=ref, group=group, rotation=rot))
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[], layout_plan=lay, flow_plans=flows)
        return sum(e.dxf.text == '水流方向' for sp in doc.blocks
                   for e in sp.query('TEXT'))
    assert count(sl.BLOCK_PLAN_UPPER_ALL) == 1 and count(sl.BLOCK_PLAN_LOWER, 2, an.PART_GIRDER) == 1
    for args in ((sl.BLOCK_PLAN_LOWER_ALL,), (sl.BLOCK_PLAN_UPPER, 1), (sl.BLOCK_PLAN_LOWER, 1, an.PART_GIRDER),
                 (sl.BLOCK_PLAN_LOWER, 2, an.PART_SLAB), (sl.BLOCK_PLAN_LOWER, 2)):
        assert count(*args) == 0, args


def _rots(sd):
    out = {}
    for s, l in ALL:
        _show(sd, s, l)
        assert sd.plan_rot_box.currentData() == sd.plan_canvas.rotation()
        out[(s, l)] = sd.plan_canvas.rotation()
    return out


def test_each_plan_keeps_its_own_rotation(sd):
    _show(sd, 0, 'upper')
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(90))
    _show(sd, 2, 'lower:主梁')
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(270))
    want = {k: {(0, 'upper'): 90, (2, 'lower:主梁'): 270}.get(k, 0) for k in ALL}
    assert _rots(sd) == want
    state = sd.diagram_state()
    sd.apply_diagram_state({})
    assert set(_rots(sd).values()) == {0}                        # 換橋不殘留
    sd.apply_diagram_state(state)
    assert _rots(sd) == want
    sd.apply_diagram_state({'plan_rotation': 90})                 # 舊檔：全部沿用，改一張只動一張
    _show(sd, 1, 'lower')
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(0))
    assert [k for k, v in _rots(sd).items() if v != 90] == [(1, 'lower')]
