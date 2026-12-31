"""v9.00：橋墩側視圖（製圖、標註、出圖）與單支大梁詳圖。"""
from __future__ import annotations

import json

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.page_check import owner_at
from bridgerepair.core.component_pick import pier_side_shapes
from bridgerepair.core.pier import compute_pier_model, pier_side_info
from bridgerepair.core.section import compute_section_model

BASE = {'spans': '3', 'length': '60', 'distribution': '3@20', 'full_width': '8.6', 'width_min': '8', 'girder_count': '3', 'girder_type': 'T型梁',
        'girder_height': '0.9', 'girder_width': '0.4', 'cantilever_width': '1.1', 'inner_slab_width': '2.6', 't_haunch_height': '0.2', 'deck': '0.2', 'railing': '0.8'}
SPEC = {'pier_type': '(多)柱式', 'cap_split': True, 'has_anti_fall': True, 'left_cant_af_enabled': True, 'shaft_long_m': 0.7}


def _doc(kind, ref=1, anns=(), spec=SPEC, flow='', cs=1.0):
    lay = layout_catalog.build_default_layout(full_width_m=8.6, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='圖', x=6, y=10, width=14, height=14, ref=ref, custom_scale=cs)]
    doc, act = cad_export.build_preview_dxf_doc(None, '橋', {**BASE, 'pier_data': json.dumps(spec)}, scale=100, annotations=list(anns), layout_plan=lay,
                                                flow_direction=flow)
    return doc, [e for i, e in enumerate(doc.modelspace()) if owner_at(i)[0] == 's'], act


def _texts(ents):
    return [e.dxf.text if e.dxftype() == 'TEXT' else e.text for e in ents if e.dxftype() in ('TEXT', 'MTEXT')]


def test_which_support_is_on_which_side():
    assert pier_side_info(1, 'left', 3) == (2, 1, 'P2', 'A1')
    assert pier_side_info(2, 'right', 3) == (2, 3, 'P1', 'A2')


@pytest.mark.parametrize('kind,ref,want', [
    (sl.BLOCK_PIER_LEFT, 1, ('←P2', 'A1→', '2G1', '1G1', 'P1橋墩-左側')), (sl.BLOCK_PIER_RIGHT, 2, ('←P1', 'A2→', '2G3', '3G3', 'P2橋墩-右側'))])
def test_dxf_names(kind, ref, want):
    texts = _texts(_doc(kind, ref, flow='L2R')[1])
    assert set(want) <= set(texts)
    assert any(('上游側' if kind == sl.BLOCK_PIER_LEFT else '下游側') in t for t in texts)


def test_annotation_box_lands_on_the_same_component():
    """點選構件的範圍（製圖區座標）與出圖的帽梁、墩身輪廓一致。"""
    pm = compute_pier_model(compute_section_model(BASE), SPEC, span_count=3)
    shapes = {s.code: s.bbox() for s in pier_side_shapes(pm, 1, 'left', af_cap_h=1.0)}
    assert {'P1上帽梁', 'P1下帽梁', 'P1墩柱', 'P1基礎'} <= set(shapes) and any('防落' in c for c in shapes)
    boxes = []
    for e in _doc(sl.BLOCK_PIER_LEFT)[1]:
        if e.dxftype() == 'LWPOLYLINE' and e.closed and e.dxf.layer == '2':
            pts = [(p[0], p[1]) for p in e.get_points()]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            boxes.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    drawn = {tuple(round(v, 2) for v in (b[0] - x0, b[1] - y0, b[2], b[3])) for b in boxes}
    for code in ('P1上帽梁', 'P1下帽梁', 'P1墩柱', 'P1基礎'):
        assert tuple(round(v, 2) for v in shapes[code]) in drawn, code


def test_annotation_only_on_its_own_pier_and_side():
    a = DefectAnnotation(id='a', view='pier_left', span_index=1, x=0.3, y=3.7, width=0.6, height=0.4, target_no='No.1', component_code='P1下帽梁')
    assert DefectAnnotation.from_dict({'id': 'a', 'view': 'pier_left', 'span_index': 1}).view == 'pier_left'
    has = lambda *k: any('P1下帽梁' in t for t in _texts(_doc(*k, anns=[a])[1]))
    assert has(sl.BLOCK_PIER_LEFT, 1)
    assert not has(sl.BLOCK_PIER_LEFT, 2) and not has(sl.BLOCK_PIER_RIGHT, 1) and not has(sl.BLOCK_PIER, 1)


def test_unknown_shaft_width_is_not_dimensioned():
    assert '70' in _texts(_doc(sl.BLOCK_PIER_LEFT)[1])
    assert '72' not in _texts(_doc(sl.BLOCK_PIER_LEFT, spec={k: v for k, v in SPEC.items() if k != 'shaft_long_m'})[1])      # 帽梁短邊 1.2 的 60%


def test_frame_is_narrow_and_other_scale_draws():
    _d, _e, act = _doc(sl.BLOCK_PIER_LEFT)
    assert act.blocks[0].effective_size()[0] < 7.5
    doc, _e, _a = _doc(sl.BLOCK_PIER_LEFT, cs=2.0)
    assert any(b.name.endswith('PIER_P1Ls') or 'PIER_P1L' in b.name for b in doc.blocks)


def test_catalog():
    titles = [i.title for i in layout_catalog.drawing_catalog(3)]
    assert {'P1橋墩側視（左側）', 'P1橋墩側視（右側）', 'P2橋墩側視（左側）'} <= set(titles)
    assert not any('橋墩側視' in i.title for i in layout_catalog.drawing_catalog(1))


@pytest.fixture
def diagram():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    sec = compute_section_model(BASE)
    w = SectionDiagramWidget()
    plan = lambda n: compute_deck_plan_model(sec, None, span_index=n, span_count=3, span_lengths=[20.0] * 3)
    w.set_model(sec)
    w.set_plan_model(plan(1), [20.0] * 3)
    w.set_pier_model(sec, compute_pier_model(sec, SPEC, span_count=3), plan_of=plan)
    w.resize(1300, 800)
    w.show()
    app.processEvents()
    yield w, app
    w.close()


def test_single_girder_detail_is_visible(diagram):
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    w, app = diagram
    w.show_tab(TAB_SECTION)
    for mode, section, detail in ((2, False, True), (0, True, True), (1, True, False)):
        w.view_box.setCurrentIndex(mode)
        app.processEvents()
        assert (w.bridge_zoom.isVisible() and w.bridge_zoom.height() > 100) is section
        assert (w.detail_canvas.isVisible() and w.detail_canvas.height() > 100) is detail


def test_pier_side_page(diagram):
    from bridgerepair.ui.annotation_list import drawing_name
    from bridgerepair.ui.diagram_tabs import TAB_PIER, TAB_PLAN
    w, app = diagram
    w.show_tab(TAB_PIER)
    w.pier_no_box.setCurrentIndex(1)
    w.pier_face_box.setCurrentIndex(w.pier_face_box.findData('left'))
    app.processEvents()
    ann = w.add_rebar_annotation()
    assert (ann.view, ann.span_index) == ('pier_left', 2) and ann.component_code.startswith('P2')
    assert drawing_name(ann) == 'P2 橋墩側視圖（左側）'
    tf = w.pier_canvas.overlay.transform()
    assert tf.max_x_m == pytest.approx(1.8)                    # 下帽梁最寬
    state = w.diagram_state()
    assert state['pier_face'] == 'left'
    w.pier_face_box.setCurrentIndex(0)
    assert ann not in w.pier_canvas.overlay.visible_items()
    w.show_tab(TAB_PLAN)
    w.goto_annotation(ann.id)
    assert w.diagram_tabs.currentIndex() == TAB_PIER and w.pier_side() == 'left' and w.current_pier_no() == 2
    w.pier_face_box.setCurrentIndex(0)
    w.apply_diagram_state(state)
    assert w.pier_side() == 'left'


def test_editor_keeps_the_side_width():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.pier_editor import PierEditor
    ed = PierEditor()
    ed.set_context_and_spec(compute_section_model(BASE), {**SPEC}, span_count=3)
    assert ed.shaft_long_edit.text() == '0.7'
    ed.shaft_long_edit.setText('0.9')
    assert float(ed.current_spec()['shaft_long_m']) == 0.9
