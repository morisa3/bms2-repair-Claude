"""v7.80.001：主梁緊貼（沒有間隙）的橋孔不編號。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import detect_plan_component
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model

BOX = {'girder_type': '箱型梁', 'girder_count': '8', 'full_width': '15.6', 'spans': '1', 'length': '28', 'girder_width': '1.85', 'cantilever': '0.4'}


def _model(spacing):
    return compute_deck_plan_model(compute_section_model({**BOX, 'girder_spacing': spacing}))


def test_touching_girders_have_no_bay_codes():
    m = _model('1.85')
    assert len(m.girders) == 8 and m.slab_panels == [] and '橋面板' not in m.note
    mid = (m.girders[0].x_right + m.girders[1].x_left) / 2
    assert detect_plan_component(m, mid - 0.1, 10.0, 0.2, 0.2) in ('1G1', '1G2')
    assert detect_plan_component(m, 0.0, 14.0, 0.2, 0.2) == 'S1-L'


def test_gapped_girders_keep_codes():
    assert [p.code for p in _model('1.95').slab_panels[:7]] == [f'1S1-{i}' for i in range(1, 8)]


@pytest.mark.parametrize('spacing, shown', [('1.85', False), ('1.95', True)])
@pytest.mark.parametrize('kind', [sl.BLOCK_PLAN_LOWER, sl.BLOCK_PLAN_LOWER_ALL])
def test_exported_plan(spacing, shown, kind):
    lay = layout_catalog.build_default_layout(full_width_m=15.6, span_length_m=28, span_count=1, scale=100)
    lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='', x=5, y=8, width=30, height=34)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', {**BOX, 'girder_spacing': spacing}, annotations=[], layout_plan=lay)
    ents = [x for e in doc.modelspace() for x in (e.virtual_entities() if e.dxftype() == 'INSERT' else [e])]
    texts = [e.dxf.text for e in ents if e.dxftype() == 'TEXT']
    assert '1G1' in texts and '1G8' in texts
    assert any(t.startswith('1S') for t in texts) is shown
