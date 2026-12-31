"""v5.40：主梁側視圖與橋跨側視圖分開出圖、主梁側視圖名稱、圖面清單停留在原位置。"""
from __future__ import annotations

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation

BRIDGE = {'spans': '3', 'length': '60', 'distribution': '3@20', 'full_width': '9', 'width_min': '8', 'girder_type': 'T型梁', 'girder_count': '4',
          'girder_height': '1.7', 'girder_width': '0.4', 'cantilever_width': '0.9', 'deck': '0.2', 'railing': '0.85'}


def _side(i, code, group='', x=5.0):
    return DefectAnnotation(id=i, view='side_left', span_index=3, x=x, y=0.0, width=1.0, height=0.2, target_no='No.2',
                            component_code=code, output_group=group)


# 外側 G1、中間 G2（未分組）、中間 G3（只寫「主梁」）、平面圖 G2 的側面彎折、橋面板端緣
ANNS = [_side('a', '3G1'), _side('b', '3G2', x=8.0), _side('c', '3G3', '主梁', x=11.0), _side('d', 'S3-L', x=14.0),
        DefectAnnotation(id='e', view='plan', span_index=3, x=3.0, y=16.0, width=0.4, height=1.0, target_no='No.2',
                         component_code='3G2', output_group='主梁', wrap_left_m=0.2)]


def _tags(*groups):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id=f'x{g}', kind=sl.BLOCK_SIDE_LEFT, label='t', x=5, y=5 + 12 * i, ref=3, group=g) for i, g in enumerate(groups)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=ANNS, layout_plan=lay)
    texts = [e.dxf.text for e in doc.modelspace().query('TEXT')]
    return sorted(t[5:] for t in texts if t.startswith('No.2 ')), [t for t in texts if '側視' in t]


def test_span_side_view_only_shows_outer_girder():
    assert _tags('')[0] == ['3G1-5L~6L', 'S3-L']                               # 中間主梁不混入
    assert _tags('3G2') == (['3G2-16L~17L', '3G2-8L~9L'], ['%%U3G2修復左側視示意圖'])
    assert _tags('3G3')[0] == ['3G3-11L~12L']                                  # 分組寫「主梁」仍歸到自己的主梁
    assert _tags('', '3G1')[0] == ['3G1-5L~6L', 'S3-L']                        # 已插入 3G1 側視圖就不重複畫


def test_each_girder_gets_its_own_drawing():
    groups = layout_catalog.output_groups_of(ANNS)
    sides = {(r, g) for k, r, g in groups if k == sl.BLOCK_SIDE_LEFT}
    assert {(3, '3G1'), (3, '3G2'), (3, '3G3')} <= sides and (3, '主梁') not in sides
    assert layout_catalog.group_drawing_title(sl.BLOCK_SIDE_RIGHT, 3, '3G2', 3) == '3G2修復右側視示意圖'
    old = sl.LayoutBlock.from_dict({'kind': 'side_left', 'ref': 3, 'group': '3G2', 'label': '🔁 S33G2修復左側視示意圖'})
    assert old.label == '🔁 3G2修復左側視示意圖'


def test_drawing_list_keeps_scroll_position():
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    app = QApplication.instance() or QApplication([])
    w = SectionDiagramWidget()
    w.set_sheet_layout_context(bridge_name='橋', full_width_m=9.0, span_length_m=20.0, span_count=6)
    w.resize(1300, 800)
    w.show_tab(6)
    w.show()
    app.processEvents()
    c = w.layout_composer
    bar = c.drawing_list.verticalScrollBar()
    assert bar.maximum() > 0
    pos = bar.maximum() * 2 // 3
    bar.setValue(pos)
    row = next(i for i in range(c.drawing_list.count()) if 'S5左側視圖' in c.drawing_list.item(i).text())
    for checked in (True, False):
        c._on_drawing_item_clicked(c.drawing_list.item(row))
        app.processEvents()
        assert bar.value() == pos and (c.drawing_list.item(row).checkState().value == 2) is checked
    # 舊版「主梁」合併圖已插入時仍列在清單，取消勾選後就不再列出
    c._plan.blocks.append(sl.LayoutBlock(id='old', kind=sl.BLOCK_SIDE_LEFT, label='', ref=2, group='主梁'))
    assert any(i.out_group == '主梁' and i.kind == sl.BLOCK_SIDE_LEFT for i in c._catalog())
    w.close()
