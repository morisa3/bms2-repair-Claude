"""v8.90：橋墩立面圖的上部結構與橋台立面圖一致，墩身標示墩號與正背面。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.cad.page_check import owner_at

BASE = {'spans': '3', 'length': '60', 'distribution': '3@20', 'full_width': '8.6', 'width_min': '8', 'girder_count': '3', 'girder_type': 'T型梁',
        'girder_height': '0.9', 'girder_width': '0.4', 'cantilever_width': '1.1', 'inner_slab_width': '2.6', 't_haunch_height': '0.2', 'deck': '0.2', 'railing': '0.8'}


def _doc(kind, ref, **vals):
    lay = layout_catalog.build_default_layout(full_width_m=8.6, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='圖', x=6, y=10, width=24, height=14, ref=ref)]
    doc, _act = cad_export.build_preview_dxf_doc(None, '橋', {**BASE, **vals}, scale=100, annotations=[], layout_plan=lay)
    return [e for i, e in enumerate(doc.modelspace()) if owner_at(i)[0] == 's']         # 只看這個圖塊


def _girders(ents):
    """主梁輪廓（相對於最左、最上的點）。"""
    out = []
    for e in ents:
        if e.dxftype() != 'LWPOLYLINE':
            continue
        pts = [(p[0], p[1]) for p in e.get_points()]
        if e.dxf.layer == '2' and e.closed and len(set(pts)) >= 5:
            out.append(pts)
    x0, y0 = min(p[0] for g in out for p in g), max(p[1] for g in out for p in g)
    return sorted(sorted((round(x - x0, 3), round(y - y0, 3)) for x, y in g) for g in out)


@pytest.mark.parametrize('girder', ['T型梁', '預力I型梁'])
def test_pier_girders_match_abutment(girder):
    vals = {'girder_type': girder, **({'girder_height': '1.4'} if 'I' in girder else {})}
    back, a1 = _doc(sl.BLOCK_PIER_BACK, 2, **vals), _doc(sl.BLOCK_SECTION_ABUT, 1, **vals)
    front, a2 = _doc(sl.BLOCK_PIER, 2, **vals), _doc(sl.BLOCK_SECTION_ABUT, 2, **vals)
    assert len(_girders(front)) == 3
    assert _girders(front) == _girders(a2) and _girders(back) == _girders(a1)


def test_outer_t_girder_is_vertical_on_the_cantilever_side():
    g = _girders(_doc(sl.BLOCK_SECTION, 0))
    assert [len(x) for x in g] == [5, 6, 5]


def test_name_in_the_shaft():
    for kind, face in ((sl.BLOCK_PIER, '正面'), (sl.BLOCK_PIER_BACK, '背面')):
        texts = [e.dxf.text for e in _doc(kind, 2) if e.dxftype() == 'TEXT']
        assert f'P2橋墩-{face}' in texts


def test_vertical_cut_keeps_everything_left():
    from bridgerepair.core.cad.view_section import _clip_right
    assert _clip_right([(0, 0), (4, 0), (4, 2), (0, 2)], 3) == [(0, 0), (3, 0), (3, 2), (0, 2)]
