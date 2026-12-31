"""v6.60：橋台分組分 A1／A2、防落編號（A1-1、P1-1）與橋台／橋墩／防落的點選與自動判讀。"""
from __future__ import annotations

import json

import pytest

from .test_v550 import PIER, VALS, _panel

from bridgerepair.core import abutment as ab
from bridgerepair.core import cad_export, section
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import (
    DefectAnnotation, detect_upper_component, refresh_abut_group, shown_group, stored_group, synced_output_group,
    VIEW_PIER, VIEW_PIER_BACK, VIEW_PLAN, VIEW_SECTION, VIEW_SIDE_LEFT,
)
from bridgerepair.core.annotation_merge import mirror_annotation
from bridgerepair.core.cad.callout_text import format_group_callout
from bridgerepair.core.component_pick import culvert_shapes, shape_at
from bridgerepair.core.pier import compute_pier_model

AF = {**PIER, 'right_cant_af_enabled': True, 'inner_af_enabled': True, 'left_cant_af_width_m': 0.3, 'right_cant_af_width_m': 0.3,
      'left_cant_af_height_m': 0.4, 'right_cant_af_height_m': 0.4}


@pytest.fixture
def sd(tmp_path):
    from PySide6.QtWidgets import QApplication
    panel = _panel(tmp_path, abutment_data=json.dumps(AF), pier_data=json.dumps(AF))
    panel.set_workspace_mode('draw')
    panel.resize(1500, 950)
    panel.show()
    QApplication.processEvents()
    yield panel.section_diagram
    panel.deleteLater()


def _by_kind(shapes, kind):
    return {s.code: s for s in shapes if s.kind == kind}


def _mid(s):
    x, y, w, h = s.bbox()
    return x + w / 2, y + h / 2


def _open_abut(sd, end):
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    from PySide6.QtWidgets import QApplication
    sd.show_tab(TAB_SECTION)
    sd.show_abut_cb.setChecked(True)
    sd.sec_abut_end_box.setCurrentIndex(end)
    QApplication.processEvents()
    sd.bridge_canvas.grab()
    sd._sync_overlays()
    return sd.bridge_canvas


def test_numbers_follow_girder_numbers():
    sec = section.compute_section_model(VALS)
    for blocks in (compute_pier_model(sec, AF, span_count=2).anti_fall_blocks,
                   ab.abutment_anti_fall(sec, ab.compute_abutment_model(sec, AF), None)[0]):
        assert [b.no for b in sorted(blocks, key=lambda b: b.center_x)] == [1, 2, 3, 4, 5]
        assert next(b.no for b in blocks if b.position == 'right_cant') == 5
    back = compute_pier_model(sec, AF, span_count=2).mirrored()
    assert min(back.anti_fall_blocks, key=lambda b: b.center_x).no == 5            # 背面左右對調，編號不變


def test_abutment_elevation_pick_and_detect(sd):
    for end, name in ((0, 'A1'), (1, 'A2')):
        c = _open_abut(sd, end)
        shapes = c.component_shapes()
        af = _by_kind(shapes, 'anti_fall')
        assert sorted(af) == [f'{name}防落-{i}' for i in range(1, 6)]
        assert (_mid(af[f'{name}防落-1'])[0] > 4.5) == (name == 'A1')               # A1 由 A2 往 A1 看，1 號在圖面右側
        wall = _by_kind(shapes, 'abutment')[f'{name}橋台']
        for s in [*af.values(), wall, *_by_kind(shapes, 'bearing').values()]:
            cx, cy = _mid(s)
            if s is wall:
                cx = 0.35
            ann = sd._on_component_picked(cx, cy)
            assert ann.component_code == s.code and ann.output_group == name       # 橋台立面圖內部仍以 A1／A2 區分
            assert c.detect_component(cx - .02, cy - .02, .04, .04) == s.code
        assert f'{name}防落-1' in format_group_callout([next(a for a in sd._annotations if a.component_code == f'{name}防落-1')], 9.0)
        lbl = c.detect_component(1.0, c._girder_h_world + 0.05, 0.1, 0.1)
        assert lbl == f'S{1 if end == 0 else 2}橋面板'


def test_drag_below_girder_reaches_abutment(sd):
    c = _open_abut(sd, 0)
    ov = c.overlay
    assert ov.below_m == pytest.approx(3.0) and ov._outer_margin(ov.transform())[1] >= 3.5
    ann = DefectAnnotation(id='X', view=VIEW_SECTION, x=0.1, y=-2.0, width=0.4, height=0.4, component_code='1G1', output_group='A1')
    ov._auto_component(ann, ov.transform())
    assert ann.component_code == 'A1橋台'


@pytest.mark.parametrize('back', [False, True])
def test_pier_elevation_pick_and_detect(sd, back):
    from bridgerepair.ui.diagram_tabs import TAB_PIER
    from PySide6.QtWidgets import QApplication
    sd.show_tab(TAB_PIER)
    sd.pier_face_box.setCurrentIndex(int(back))
    QApplication.processEvents()
    c = sd.pier_canvas
    c.grab()
    assert sd.pier_is_back() is back
    shapes = c.component_shapes()
    af = _by_kind(shapes, 'anti_fall')
    assert sorted(af) == [f'P1防落-{i}' for i in range(1, 6)] and (_mid(af['P1防落-1'])[0] > 4.5) is back
    sd.start_component_pick()
    assert c.overlay.is_pick_mode()
    for s in [*af.values(), *_by_kind(shapes, 'shaft').values(), *_by_kind(shapes, 'bearing').values()]:
        ann = sd._on_component_picked(*_mid(s))
        assert ann.component_code == s.code and ann.view == (VIEW_PIER_BACK if back else VIEW_PIER)
    new = sd.add_rebar_annotation(view=VIEW_PIER_BACK if back else VIEW_PIER)
    assert new.component_code == 'P1帽梁'                                           # 新增預設落在帽梁
    girder = next(s for s in shapes if s.kind == 'girder')
    assert girder.code.startswith('2G' if back else '1G') and c.detect_component(*(v - .02 for v in _mid(girder)), .04, .04) == girder.code
    c.overlay._auto_component(new, c.overlay.transform())
    assert new.component_code == 'P1帽梁'


def test_side_view_detects_supports_and_groups(sd):
    from PySide6.QtWidgets import QApplication
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.show_tab(TAB_SIDE)
    sd.span_box.setCurrentIndex(sd.span_box.findData(1))
    QApplication.processEvents()
    c = sd.side_canvas
    c.grab()
    sd._sync_overlays()
    shapes = c.support_shapes()
    codes = {s.code for s in shapes}
    assert {'A1橋台', 'A1防落-1', 'P1防落-1', 'P1帽梁', 'P1墩柱'} <= codes, codes
    assert 'A1防落-5' in {s.code for s in sd.side_canvas_right.support_shapes()}
    assert not any('防落' in s.code for s in c.support_shapes('1G2'))               # 內側主梁：防落被遮住
    for s in shapes:
        if s.kind == 'anti_fall':
            assert c.detect_component(*(v - .01 for v in _mid(s)), .02, .02) == s.code
    af = next(s for s in shapes if s.code == 'A1防落-1')
    ann = sd._on_component_picked(*_mid(af)) if sd._current_view_kind() == VIEW_SIDE_LEFT else None
    assert ann is not None and (ann.component_code, ann.output_group) == ('A1防落-1', 'A1橋台')
    ann.x, ann.y, ann.width, ann.height, ann.shape_poly = 6.0, 0.4, 0.4, 0.4, []
    c.overlay._auto_component(ann, c.overlay.transform())
    assert (ann.component_code, ann.output_group) == ('1G1', '')                    # 移到主梁上，取消橋台分組


def test_end_diaphragm_goes_to_abutment_group(sd):
    pm = sd._plan_model
    ends = [d for d in pm.diaphragms if d.is_end]
    first, last = next(d for d in ends if d.y_ratio < .5), next(d for d in ends if d.y_ratio > .5)
    mid = next((d for d in pm.diaphragms if not d.is_end), None)

    def grp(d, cur=''):
        a = DefectAnnotation(id='D', view=VIEW_PLAN, span_index=pm.span_index, component_code=d.code, output_group=cur)
        refresh_abut_group(a, pm)
        return a.output_group
    assert grp(first) == 'A1橋台' and grp(first, '橋台') == 'A1橋台' and grp(first, '自訂') == '自訂'
    assert grp(last) == '' and (mid is None or grp(mid, 'A1橋台') == '')             # 橋墩端與中隔梁仍為橫隔梁
    src = DefectAnnotation(id='D', view=VIEW_PLAN, span_index=1, x=first.x0, y=0.1, width=.3, height=.2, component_code=first.code, output_group='A1橋台')
    out = mirror_annotation(src, axis='y', axis_pos=7.5, ref_width_m=9.0, ref_height_m=15.0, new_id='E', plan_model=pm)
    assert out.component_code != first.code and out.output_group == ''
    # 同步備註時橋台分組不套到中隔梁
    other = DefectAnnotation(id='F', view=VIEW_PLAN, span_index=1, component_code=last.code)
    assert synced_output_group(other, src, pm) == ''


def test_plan_ends_upper_plan_and_culvert(sd):
    from bridgerepair.core.annotations import detect_plan_component
    pm = sd._plan_model
    assert pm.girder_y0_m > 0
    assert detect_plan_component(pm, 4, -0.8, .4, .4) == 'A1橋台'
    assert detect_plan_component(pm, 4, 15.5, .4, .4) != 'A2橋台'                    # 第 1 跨尾端是 P1
    assert [detect_upper_component(pm, x, .1) for x in (0.0, 4.0, 8.9)] == ['S1-L護欄', 'S1橋面', 'S1-R護欄']
    box = section.compute_section_model({'girder_type': '箱型涵洞', 'spans': '2', 'length': '8', 'full_width': '9', 'deck': '0.4'})
    if box.is_culvert:
        geo = section.culvert_geometry(box)
        shapes = culvert_shapes(geo)
        assert {'頂板', '底板', 'A1端牆', 'A2端牆', 'P1中隔板'} == {s.code for s in shapes}
        assert shape_at(shapes, geo['headwall'] / 2, geo['total_height'] / 2).code == 'A1端牆'


def test_group_names_in_note_dialog(sd):
    from bridgerepair.ui.annotation_note_dialog import PRESET_GROUPS, AnnotationNoteDialog
    assert 'A1橋台' in PRESET_GROUPS and 'A2橋台' in PRESET_GROUPS and '橋台' not in PRESET_GROUPS
    assert shown_group(VIEW_SECTION, 'A1') == 'A1橋台' and stored_group(VIEW_SECTION, 'A1橋台') == 'A1'
    assert stored_group(VIEW_PLAN, 'A2') == 'A2橋台' and stored_group(VIEW_SECTION, '') == ''
    ann = DefectAnnotation(id='A', view=VIEW_SECTION, component_code='A1防落-2', output_group='A1')
    d = AnnotationNoteDialog(ann)
    assert d.group_box.currentText() == 'A1橋台' and d.group_box.findText('A1') < 0


def test_dxf_labels_and_group_title():
    def texts(kind, no):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=15, span_count=2, scale=100)
        lay.blocks = [sl.LayoutBlock(id='a', kind=kind, label='t', x=5, y=10, ref=no)]
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', {**VALS, 'pier_data': json.dumps(AF), 'abutment_data': json.dumps(AF)},
                                                  scale=100, annotations=[], layout_plan=lay)
        ents = list(doc.modelspace()) + [e for b in doc.blocks if not b.name.startswith('*') for e in b]
        return {e.dxf.text if e.dxftype() == 'TEXT' else e.text: e.dxf.insert.x for e in ents if e.dxftype() in ('TEXT', 'MTEXT')}
    for no in (1, 2):
        t = texts(sl.BLOCK_SECTION_ABUT, no)
        assert {f'A{no}-{i}' for i in range(1, 6)} <= set(t)
    assert {f'P1-{i}' for i in range(1, 6)} <= set(texts(sl.BLOCK_PIER, 1))
    assert layout_catalog.group_drawing_title(sl.BLOCK_PLAN_LOWER, 1, 'A1橋台', 3) == 'A1橋台修復平面示意圖'
