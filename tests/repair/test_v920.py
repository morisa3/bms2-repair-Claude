"""v9.20：全橋下構平面圖合併各分跨平面圖。"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.page_check import owner_at
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model
from bridgerepair.ui.diagram_tabs import TAB_PLAN
from bridgerepair.ui.section_diagram import SectionDiagramWidget

BASE = {'spans': '2', 'length': '26', 'distribution': '11+15', 'full_width': '8.6', 'width_min': '8', 'girder_count': '3', 'girder_type': 'T型梁',
        'girder_height': '0.9', 'girder_width': '0.4', 'cantilever_width': '1.1', 'inner_slab_width': '2.6', 't_haunch_height': '0.2', 'deck': '0.2', 'railing': '0.8'}
SPANS = [11.0, 15.0]


def _ann(i, span, x, y, **kw):
    return DefectAnnotation(id=i, view='plan', span_index=span, x=x, y=y, width=1.0, height=0.6, target_no=f'No.{i}', **kw)


@pytest.fixture
def widget():
    app = QApplication.instance() or QApplication([])
    assert app is not None
    sec = compute_section_model(BASE)

    def plan(i):
        return compute_deck_plan_model(sec, None, span_index=i, span_count=2, span_lengths=SPANS, abut_backwall_m=0.3, abut_seat_m=0.6, pier_cap_short_m=1.2)

    w = SectionDiagramWidget()
    w.set_model(sec)
    w.set_plan_model(plan(1), SPANS, plan_of=plan)
    w.show_tab(TAB_PLAN)
    w.plan_layer_box.setCurrentIndex(w.plan_layer_box.findData('lower'))
    w.span_box.setCurrentIndex(w.span_box.findData(0))
    w.resize(1500, 1000)
    yield w
    w.deleteLater()


def _drawn(canvas, monkeypatch):
    """實際畫一次，收集寫在圖上的文字。"""
    got = []

    class Spy(QPainter):
        def drawText(self, *a):
            got.extend(x for x in a if isinstance(x, str))
            return super().drawText(*a)

    import bridgerepair.ui.deck_plan_canvas as mod
    monkeypatch.setattr(mod, 'QPainter', Spy)
    canvas.resize(1400, 900)
    canvas.render(QPixmap(canvas.size()))
    return ' '.join(got)


@pytest.mark.parametrize('rot', [0, 90, 270])
def test_lower_plan_merges_every_span(widget, monkeypatch, rot):
    widget.plan_rot_box.setCurrentIndex(widget.plan_rot_box.findData(rot))
    txt = _drawn(widget.plan_canvas, monkeypatch)
    for want in ('全橋下構平面圖', '1G1', '2G1', '1S1-1', '2S1-1', 'P1', '1D1-1', '2D1-2'):
        assert want in txt, want


@pytest.mark.parametrize('rot', [0, 90, 270])
def test_single_span_shows_every_diaphragm_code(widget, monkeypatch, rot):
    widget.span_box.setCurrentIndex(widget.span_box.findData(1))
    widget.plan_rot_box.setCurrentIndex(widget.plan_rot_box.findData(rot))
    txt = _drawn(widget.plan_canvas, monkeypatch)
    codes = [d.code for d in widget.plan_canvas._model.diaphragms]
    assert codes and all(c in txt for c in codes)


def test_layer_stays_and_upper_is_still_simple(widget, monkeypatch):
    assert widget.plan_layer_box.currentData() == 'lower'
    widget.plan_layer_box.setCurrentIndex(widget.plan_layer_box.findData('upper'))
    txt = _drawn(widget.plan_canvas, monkeypatch)
    assert '全橋簡單平面圖' in txt and '2G1' not in txt


def test_defects_use_the_plan_of_their_own_span(widget):
    b = _ann('b', 2, 1.1, 3.0)
    widget.set_annotations([b])
    widget.plan_canvas.render(QPixmap(widget.plan_canvas.size()))
    ov = widget.plan_canvas.overlay
    b = next(a for a in ov._items if a.id == 'b')
    assert ov.span_offset(b) == 11.0
    ov._auto_component(b, ov.transform())
    assert b.component_code.startswith('2')
    b.y = -4.0                     # 往回拖過橋墩：改屬第 1 跨，全橋位置不變
    ov.rehome(b)
    assert (b.span_index, b.y) == (1, 7.0) and b.component_code.startswith('1')
    b.y = 11.5
    ov.rehome(b)
    assert (b.span_index, b.y) == (2, 0.5) and b.component_code.startswith('2')


def test_picked_component_belongs_to_the_clicked_span(widget):
    widget._on_component_picked(3.0, 11.0 + 4.0)
    a = widget._annotations[-1]
    assert a.span_index == 2 and a.component_code.startswith('2S') and 0 <= a.y < 15.0


def _block(rot):
    lay = layout_catalog.build_default_layout(full_width_m=8.6, span_length_m=11)
    lay.blocks = [sl.LayoutBlock(id='s', kind=sl.BLOCK_PLAN_LOWER_ALL, label='圖', x=6, y=5, width=14, height=34, rotation=rot)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', dict(BASE), scale=100, annotations=[], layout_plan=lay)
    out = []
    for i, e in enumerate(doc.modelspace()):
        if owner_at(i)[0] == 's':
            out.extend(e.virtual_entities() if e.dxftype() == 'INSERT' else [e])      # 橫式是旋轉的圖塊
    return out


@pytest.mark.parametrize('rot', [0, 90, 270])
def test_dxf_has_each_dimension_and_pier_name_once(rot):
    ents = _block(rot)
    texts = [(e.dxf.text, e.dxf.align_point if e.dxf.hasattr('align_point') else e.dxf.insert) for e in ents if e.dxftype() == 'TEXT']
    names = [t for t, _ in texts]
    assert names.count('860') == 1 and names.count('2600') == 1 and names.count('P1') == 1
    assert names.count('1100') == 1 and names.count('1500') == 1
    assert not any('P1帽梁' in t for t in names) and {'1G1', '2G1'} <= set(names)
    pos = dict(texts)
    ends = sorted(t for t in names if t.startswith('1D') and t.endswith('-1'))
    d1, d2 = pos[ends[-1]], pos['2D1-1']
    assert abs(d1.x - d2.x) + abs(d1.y - d2.y) >= (0.5 if rot == 0 else 1.8)
