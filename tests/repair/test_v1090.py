"""v10.90：護欄內側視圖（從車道往外看，只畫上構）與舊式穿透式護欄尺寸衝突檢核。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export, open_railing as rail
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import RAIL_INNER, DefectAnnotation, ExtensionLine, is_rail_inner, shares_callout
from bridgerepair.core.budget.components import places
from bridgerepair.core.cad import _state
from bridgerepair.core.drawing_marks import drawing_marks
from bridgerepair.core.export_check import missing_annotations
from bridgerepair.core.section import compute_section_model
from bridgerepair.ui.annotation_list import drawing_name

from .test_v480 import sd  # noqa: F401
from .test_v1080 import BASIC, BRIDGE


def _d(text):
    d, issues = rail.parse(text)
    assert d is not None, issues
    return d


def _ann(i, view, group=RAIL_INNER, code='S1-LI', **kw):
    return DefectAnnotation(id=i, view=view, span_index=1, x=2.0, y=0.1, width=1.0, height=0.4, target_no='No.1', component_code=code, output_group=group, **kw)


# ── 尺寸衝突 ──

@pytest.mark.parametrize('text,height,spans,word', [
    (BASIC, 0.60, (), '已達護欄高度 60 cm'),
    (BASIC, 0.72, (), '上下開口各只剩 2.5 cm'),
    (BASIC, 0.0, (), '護欄高度未填'),
    (BASIC + '；凸出=45', 0.85, (), '立柱凸出 45 cm 偏大'),
    (BASIC + '；橋名柱=60x70', 0.85, (), '橋名柱高 70 cm 低於護欄高度'),
    (BASIC.replace('數=8', '數=8,40'), 0.85, [(1, 10.0), (2, 10.0)], '第 2 跨 40 支立柱'),
])
def test_conflicts(text, height, spans, word):
    out = rail.conflicts(_d(text), height, spans)
    assert len(out) == 1 and word in out[0]


def test_no_conflict_and_drawing_stays_inside_height():
    assert rail.conflicts(_d(BASIC + '；凸出=8；橋名柱=60x105'), 0.85, [(1, 10.0)]) == []
    high_base = _d('基座=55；立柱數=8；立柱寬=30；橫柱高=10')          # 基座高但放得下：照實際尺寸畫
    assert rail.conflicts(high_base, 0.85) == [] and rail.elevation(high_base, 0.85, 10.0).base[3] == pytest.approx(0.55)
    e = rail.elevation(_d(BASIC), 0.60, 10.0)
    assert e.base[3] < e.rails[0][1] < e.rails[0][3] < e.rails[1][1] < e.rails[1][3] == pytest.approx(0.60)


# ── 內側前後關係 ──

def test_inner_front_follows_outer_unless_set():
    assert [(_d(BASIC + t).rail_front, _d(BASIC + t).inner_rail_front) for t in ('', '；前後=橫柱在前', '；內側前後=橫柱在前', '；前後=橫柱在前；內側前後=立柱在前')] == [
        (False, False), (True, True), (False, True), (True, False)]
    d = _d(BASIC + '；內側前後=橫柱在前')
    assert rail.elevation(d, 0.85, 10.0).rail_front is False and rail.elevation(d, 0.85, 10.0, inner=True).rail_front is True


@pytest.mark.parametrize('outer', rail.FRONTS)
@pytest.mark.parametrize('inner', rail.FRONTS)
def test_section_matches_both_faces(outer, inner):
    parts = rail.section_parts(_d(f'{BASIC}；前後={outer}；內側前後={inner}'), 0.4, 0.85)
    post, r = parts[1][1], parts[2][1]
    assert (r[0] <= post[0] + 1e-9) == (outer == rail.RAIL_FRONT) and (r[2] >= post[2] - 1e-9) == (inner == rail.RAIL_FRONT)


# ── 圖面清單與出圖 ──

def _plan(*keys, spans=1):
    plan = layout_catalog.build_default_layout(full_width_m=6, span_length_m=10, span_count=spans, scale=100)
    for b in plan.blocks:
        b.visible = False
    cat = {i.key: i for i in layout_catalog.drawing_catalog(spans)}
    ctx = dict(full_width_m=6, span_length_m=10, span_count=spans)
    for k in keys:
        layout_catalog.place_drawing(plan, cat[k], 0, context=ctx)
    return plan


def test_catalog_lists_inner_views_each_span():
    cat = {i.key: i.title for i in layout_catalog.drawing_catalog(2)}
    assert cat['side_right__護欄內側'] == 'S1左護欄內側視圖' and cat['side_left_s2__護欄內側'] == 'S2右護欄內側視圖'
    anns = [_ann('a', 'side_right')]
    assert len([i for i in layout_catalog.drawing_catalog(1, groups=layout_catalog.output_groups_of(anns)) if i.out_group == RAIL_INNER]) == 2      # 不重複列


def test_dxf_draws_inner_only_in_its_own_view():
    anns = [_ann('in', 'side_right'), _ann('out', 'side_right', '', 'S1-R護欄')]
    vals = {**BRIDGE, 'spans': '1', 'length': '10', 'distribution': '10', 'railing_detail': BASIC}

    def build(*keys):
        cad_export.build_preview_dxf_doc(None, '橋', vals, annotations=anns, layout_plan=_plan(*keys))
        return {a.id for a, _w in missing_annotations(anns)}
    assert build('side_right') == {'in'}
    assert build('side_right__護欄內側') == {'out'}
    assert build('side_right', 'side_right__護欄內側') == set()
    assert build('side_left__護欄內側') == {'in', 'out'}


def test_inner_dxf_has_no_substructure_and_measures_from_deck():
    vals = {**BRIDGE, 'spans': '1', 'length': '10', 'distribution': '10', 'railing_detail': BASIC + '；橋名柱=60x105'}
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', vals, annotations=[_ann('in', 'side_right')], layout_plan=_plan('side_right__護欄內側'))
    texts = ' '.join(t.dxf.text for t in doc.modelspace().query('TEXT'))
    assert '左護欄內側視圖' in texts and '護欄85' in texts and '板厚20' in texts and '梁高' not in texts
    assert _state.ANN_DRAWN or _state.ANN_TEXT


def test_marks_point_to_inner_drawing():
    anns = [_ann('in', 'side_right')]
    items = layout_catalog.drawing_catalog(1, groups=layout_catalog.output_groups_of(anns))
    marks = drawing_marks(items, _plan('side_right'), anns)
    assert [k for k, m in marks.items() if m.missing or m.text] == ['side_right__護欄內側'] and marks['side_right__護欄內側'].missing


def test_annotation_identity_and_storage():
    a, b = _ann('in', 'side_right'), _ann('out', 'side_right', '', 'S1-R護欄')
    assert is_rail_inner(a) and not is_rail_inner(b) and not shares_callout(a, b)
    assert drawing_name(a) == 'S1 左護欄內側視圖' and drawing_name(b) == 'S1 右側視圖'
    assert places(a) == [(1, '橋護欄')]                                        # 預算書構件
    ln = ExtensionLine.from_dict(ExtensionLine('e', 'side_right', group=RAIL_INNER).to_dict())
    assert ln.group == RAIL_INNER and 'group' not in ExtensionLine('e', 'side_right').to_dict()


# ── 製圖區 ──

def _mode(sd, m):  # noqa: F811
    sd.side_view_box.setCurrentIndex(sd.side_view_box.findData(m))


def test_dropdown_annotates_the_right_railing(sd):  # noqa: F811
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.show_tab(TAB_SIDE)
    _mode(sd, 'in_left')
    assert sd.side_canvas.is_inner() and sd.side_girder_box.isHidden() and sd.side_break_spin.isHidden()
    a = sd.add_rebar_annotation()
    n = a.span_index
    assert (a.view, a.output_group, a.component_code, a.y) == ('side_right', RAIL_INNER, f'S{n}-LI', 0.0)
    assert [x.id for x in sd.side_canvas.overlay.visible_items()] == [a.id]
    ln = sd.add_extension_line(0, 0, 1, 0)
    assert ln.group == RAIL_INNER and sd.side_canvas.overlay.visible_extension_lines()
    _mode(sd, 'right')                                       # 橋外側的右側視圖看不到內側標註
    assert not sd.side_canvas.is_inner() and not sd.side_girder_box.isHidden()
    assert not sd.side_canvas.overlay.visible_items() and not sd.side_canvas.overlay.visible_extension_lines()
    _mode(sd, 'in_right')
    b = sd.add_rebar_annotation()
    assert (b.view, b.component_code) == ('side_left', f'S{n}-RI') and [x.id for x in sd.side_canvas.overlay.visible_items()] == [b.id]
    _mode(sd, 'in_both')
    assert [[x.id for x in c.overlay.visible_items()] for c in (sd.side_canvas, sd.side_canvas_right)] == [[a.id], [b.id]]
    assert sd._side_canvas_and_zoom('left')[0] is sd.side_canvas_right and sd._side_canvas_and_zoom('right')[0] is sd.side_canvas
    shp = sd._component_shapes_for('side_right')
    assert len(shp) == 1 and shp[0].code == f'S{n}-LI' and shp[0].bbox()[1] == 0.0


def test_mode_is_restored_and_outer_views_unchanged(sd):  # noqa: F811
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.show_tab(TAB_SIDE)
    for mode, sides in (('both', ('left', 'right')), ('in_both', ('right', 'left')), ('left', ('left',)), ('in_left', ('right',)), ('right', ('right',)), ('both', ('left', 'right'))):
        _mode(sd, mode)
        assert (sd.side_canvas.side(), sd.side_canvas_right.side())[:len(sides)] == sides and sd.side_canvas.is_inner() == mode.startswith('in_')


def test_conflicts_reach_export_check(sd):  # noqa: F811
    from bridgerepair.ui.export_check_dialog import ExportCheckDialog, ExportReport
    sd._model = compute_section_model({**BRIDGE, 'railing': '0.6', 'railing_detail': BASIC})
    found = sd.railing_conflicts()
    assert found and '已達護欄高度 60 cm' in found[0]
    r = ExportReport(conflicts=found)
    dlg = ExportCheckDialog(r)
    assert r.needs_confirm and dlg.tree.topLevelItem(0).child(0).text(0) == found[0]
    sd._model = compute_section_model({**BRIDGE, 'railing_detail': BASIC})
    assert sd.railing_conflicts() == []
