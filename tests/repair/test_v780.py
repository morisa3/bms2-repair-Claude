"""v7.80：出圖清單標示各圖面的缺失與未出圖者；標示須與實際匯出結果一致。"""
from __future__ import annotations

import pytest

pytest.importorskip('PySide6')

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .test_v480 import BRIDGE
from .test_v720 import _ann
from .test_v740 import CTX

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.drawing_marks import drawing_marks, numbers_text
from bridgerepair.core.export_check import missing_annotations

PARTS = ('主梁', '橫隔梁', '橋面板')


def _anns():
    out = [_ann('g', 'plan', 2, 5, 'No.1'), _ann('d', 'plan', 5, 9, 'No.2'), _ann('p2', 'plan', 2, 5, 'No.3'), _ann('u', 'plan_upper', 2, 5, 'No.4'),
           _ann('s', 'section', 2, 0.5, 'No.5'), _ann('sa', 'section', 2, 0.5, 'No.6'), _ann('pr', 'pier', 2, 1, 'No.7'),
           _ann('sl', 'side_left', 4, 0.5, 'No.8'), _ann('grp', 'plan', 4, 12, 'No.9'), _ann('nn', 'plan', 4, 15, '')]
    kw = {'g': dict(component_code='1G1'), 'd': dict(component_code='1S1'), 'p2': dict(component_code='2G1', span_index=2),
          'sa': dict(output_group='A2'), 'sl': dict(component_code='1G2'), 'grp': dict(component_code='1S2', output_group='A區')}
    return [replace(a, **{'component_code': '', 'span_index': 1, 'output_group': '', **kw.get(a.id, {})}) for a in out]


def _setup(anns):
    plan = layout_catalog.build_initial_layout(**CTX)
    for b in plan.blocks:
        b.visible = False
    return plan, layout_catalog.drawing_catalog(3, groups=layout_catalog.output_groups_of(anns), plan_parts=PARTS)


def _item(cat, kind, ref=0, group=''):
    return next(x for x in cat if (x.kind, x.ref, x.out_group) == (kind, ref, group))


def _ids(anns):
    return {a.id for a in anns}


def test_marks_point_to_right_drawing():
    anns = _anns()
    plan, cat = _setup(anns)
    m = drawing_marks(cat, plan, anns, span_count=3, parts=PARTS)
    miss = {k: _ids(v.missing) for k, v in m.items() if v.missing}
    key = lambda *a: _item(cat, *a).key      # noqa: E731
    assert miss == {
        key(sl.BLOCK_PLAN_LOWER, 1): {'g', 'd', 'sl', 'nn'}, key(sl.BLOCK_PLAN_LOWER, 1, 'A區'): {'grp'}, key(sl.BLOCK_PLAN_LOWER, 2): {'p2'},
        key(sl.BLOCK_PLAN_UPPER, 1): {'u'}, key(sl.BLOCK_SECTION): {'s'}, key(sl.BLOCK_SECTION_ABUT, 2): {'sa'}, key(sl.BLOCK_PIER, 1): {'pr'}}
    side = m[key(sl.BLOCK_SIDE_LEFT, 1, '1G2')]
    assert _ids(side.area) == {'sl'} and not side.text and not side.missing


@pytest.mark.parametrize('chosen', [
    [], [(sl.BLOCK_PLAN_LOWER, 1)], [(sl.BLOCK_PLAN_LOWER, 1, '主梁')], [(sl.BLOCK_PLAN_LOWER, 1, 'A區'), (sl.BLOCK_PLAN_LOWER, 1)],
    [(sl.BLOCK_PLAN_LOWER, 1, '橋面板')], [(sl.BLOCK_PLAN_LOWER_ALL,)], [(sl.BLOCK_SECTION_ABUT, 2), (sl.BLOCK_PIER, 1), (sl.BLOCK_SIDE_LEFT, 1)],
    [(sl.BLOCK_PLAN_UPPER, 1), (sl.BLOCK_SECTION,), (sl.BLOCK_PLAN_LOWER, 2)]])
def test_marks_agree_with_exported_drawing(chosen):
    """清單說未出圖的，匯出前檢查也必須說未出圖；反之亦然。"""
    anns = _anns()
    plan, cat = _setup(anns)
    for i, c in enumerate(chosen):
        layout_catalog.place_drawing(plan, _item(cat, *c), i, context=CTX)
    m = drawing_marks(cat, plan, anns, span_count=3, parts=PARTS)
    cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=anns, layout_plan=plan)
    assert {a.id for v in m.values() for a in v.missing} == {a.id for a, _why in missing_annotations(anns)}


def test_hidden_block_reserves_callout_width():
    anns = _anns()
    plan, cat = _setup(anns)
    it = _item(cat, sl.BLOCK_PLAN_LOWER, 1)
    w0 = layout_catalog.find_block(plan, it.kind, it.ref).width
    b = layout_catalog.place_drawing(plan, it, 0, context={**CTX, 'callout_kinds': sl.callout_block_kinds(anns)})
    assert b.width == pytest.approx(w0 + sl.CALLOUT_RESERVE_W_M, abs=0.02)


def test_numbers_text():
    f = lambda *nos: numbers_text([_ann(str(i), 'plan', 1, 1, n) for i, n in enumerate(nos)])     # noqa: E731
    assert f('No.10', 'No.2', 'No.2') == 'No.2、10'
    assert f('No.1', '', '') == 'No.1、未編號 2 處'
    assert f(*(f'No.{i}' for i in range(1, 9))) == 'No.1、2、3、4、5…等 8 個'


def test_list_and_place_missing():
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    anns = _anns()
    plan, _cat = _setup(anns)
    c = SheetLayoutComposer()
    c.set_bridge_context(bridge_name='橋', photos=[], saved_plan=plan, **{k: v for k, v in CTX.items()})
    c._plan_parts, c._out_groups = list(PARTS), layout_catalog.output_groups_of(anns)
    c.set_cad_preview_source(data=None, excel_values={**BRIDGE, 'spans': '3'}, annotations=anns)

    def rows():
        return [c.drawing_list.item(i) for i in range(c.drawing_list.count())]

    def row(kind, ref=0, group=''):
        k = _item(c._catalog(), kind, ref, group).key
        return next(r for r in rows() if r.data(Qt.ItemDataRole.UserRole) == k)
    assert '● No.1、2、8、未編號 1 處 未出圖' in row(sl.BLOCK_PLAN_LOWER, 1).text()
    assert '○ No.8 僅範圍' in row(sl.BLOCK_SIDE_LEFT, 1, '1G2').text() and '○' in row(sl.BLOCK_PLAN_LOWER, 1, '主梁').text()
    assert any('1 處未出圖' in r.text() for r in rows() if r.text().lstrip('▸▾ ').startswith('S2'))
    assert not c.place_missing_btn.isHidden() and '（7 張）' in c.place_missing_btn.text()
    c._plan.blocks.append(sl.LayoutBlock(id='big', kind=sl.BLOCK_NOTES, label='', x=2, y=6, width=70, height=30))      # 第一頁幾乎占滿
    c.place_missing_drawings()
    assert c.place_missing_btn.isHidden() and not any('未出圖' in r.text() for r in rows())
    assert '● No.1、2、8、未編號 1 處' in row(sl.BLOCK_PLAN_LOWER, 1).text()
    # 放不下的接到新圖頁，彼此不重疊
    assert c._plan.page_count > 1 and c._page == 0
    for p in range(c._plan.page_count):
        bs = c._plan.blocks_on_page(p)
        for i, a in enumerate(bs):
            for b in bs[i + 1:]:
                (aw, ah), (bw, bh) = a.effective_size(), b.effective_size()
                assert not (a.x < b.x + bw and a.x + aw > b.x and a.y < b.y + bh and a.y + ah > b.y)
    # 刪除缺失後標示跟著消失
    c.set_cad_preview_source(annotations=[a for a in anns if a.view != 'pier'])
    assert '●' not in row(sl.BLOCK_PIER, 1).text()
    c.deleteLater()
