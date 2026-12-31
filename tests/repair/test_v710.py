"""v7.10：下構平面圖任兩種構件合併成一張出圖。"""
from __future__ import annotations

import pytest

from .test_v480 import BRIDGE as _BASE

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, plan_group_parts, plan_part_pairs

BRIDGE = {**_BASE, 'girder_spacing': '2.2'}      # 梁間要有間隙才有橋孔編號
PAIRS = ['主梁＋橫隔梁', '主梁＋橋面板', '橫隔梁＋橋面板']


def _ann(i, code, x, y, **kw):
    return DefectAnnotation(id=i, view='plan', span_index=3, x=x, y=y, width=0.4, height=1.0, target_no=f'No.{i}', component_code=code, **kw)


ANNS = [_ann('1', '3G2', 3.0, 5.0), _ann('2', '3D1-1', 2.0, 0.3), _ann('3', '3S1-1', 1.5, 9.0)]


def _draw(*groups, anns=ANNS):
    """各圖面 → (引線編號, 有寫的構件編碼種類)；圖面左右錯開以區分。"""
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id=f'p{i}', kind=sl.BLOCK_PLAN_LOWER, label='', page=i, x=5, y=12, width=25.6, height=25.8, ref=3, group=g)
                  for i, g in enumerate(groups)]
    lay.page_count = len(groups)
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    msp, out = doc.modelspace(), []
    for i in range(len(groups)):
        oy = lay.model_origin_of_page(i)[1]
        on = [e for e in msp.query('TEXT MTEXT') if oy <= e.dxf.insert.y < oy + lay.sheet_height_m]
        nos = sorted({e.plain_text().split('\n')[0] for e in on if e.dxftype() == 'MTEXT' and e.plain_text().startswith('No.')})
        texts = [e.dxf.text for e in on if e.dxftype() == 'TEXT']
        out.append((nos, {c for c in 'GDS' if any(t.startswith(f'3{c}') and t[2:3].isdigit() and '修復' not in t for t in texts)}, texts))
    return out


def test_catalog_lists_pairs_once():
    items = layout_catalog.drawing_catalog(3, [], groups=[(sl.BLOCK_PLAN_LOWER, 2, PAIRS[0])])
    got = [i for i in items if i.kind == sl.BLOCK_PLAN_LOWER and i.ref == 2]
    assert [i.out_group for i in got] == ['', '主梁', '橫隔梁', '橋面板', *PAIRS] and len({i.key for i in items}) == len(items)
    assert plan_part_pairs(['頂板', '底板']) == [] and plan_part_pairs(['主梁', '橋面板']) == [] and plan_part_pairs([]) == []
    assert plan_group_parts('主梁＋橋面板') == ('主梁', '橋面板') and plan_group_parts('') == plan_group_parts('A1橋台') == ()
    assert layout_catalog.group_drawing_title(sl.BLOCK_PLAN_LOWER, 2, PAIRS[0], 3) == 'S2主梁、橫隔梁修復平面示意圖'


@pytest.mark.parametrize('group,nos,codes', [(PAIRS[0], ['No.1', 'No.2'], {'G', 'D'}), (PAIRS[1], ['No.1', 'No.3'], {'G', 'S'}),
                                             (PAIRS[2], ['No.2', 'No.3'], {'D', 'S'})])
def test_pair_drawing_shows_both_and_total_shows_the_rest(group, nos, codes):
    pair, total = _draw(group, '')
    assert pair[:2] == (nos, codes) and any('、' in t and '修復平面' in t for t in pair[2])
    assert sorted(nos + total[0]) == ['No.1', 'No.2', 'No.3']


def test_pair_merges_same_number_and_single_part_unchanged():
    from dataclasses import replace
    same = [ANNS[0], replace(ANNS[2], target_no='No.1')]
    (nos, _c, _t), = _draw(PAIRS[1], anns=same)
    assert nos == ['No.1']
    assert [d[:2] for d in _draw('主梁', '橋面板')] == [(['No.1'], {'G'}), (['No.3'], {'S'})]


def test_layout_round_trip_and_insert():
    plan = layout_catalog.build_initial_layout(full_width_m=9, span_length_m=20, span_count=3)
    item = next(i for i in layout_catalog.drawing_catalog(3, []) if i.out_group == PAIRS[1] and i.ref == 3)
    layout_catalog.place_drawing(plan, item, 0, context={'full_width_m': 9, 'span_length_m': 20}, rotation=90)
    rt = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    assert layout_catalog.item_placement(rt, item) == 0 and rt.blocks[-1].rotation == 90 and '主梁＋橋面板' in rt.blocks[-1].label
