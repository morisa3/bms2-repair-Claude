"""v8.40：圖名欄直接帶入系統預設圖名，可修改；刪除或改回相同文字＝恢復預設。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog

from .test_v480 import BRIDGE

pytest.importorskip('PySide6.QtWidgets')


@pytest.fixture
def lc():
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    _load(c, '甲橋')
    yield c
    c.deleteLater()


def _load(c, name):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    B = sl.LayoutBlock
    lay.blocks = [B(id='u', kind=sl.BLOCK_PLAN_UPPER, label='上構', x=5, y=10, width=13, height=26, ref=1),
                  B(id='r', kind=sl.BLOCK_PLAN_UPPER, label='上構', x=20, y=40, width=13, height=26, ref=2, rotation=90),
                  B(id='s', kind=sl.BLOCK_SIDE_LEFT, label='側視', x=25, y=10, width=26, height=11, ref=1, custom_scale=0.8),
                  B(id='d', kind=sl.BLOCK_SECTION_DETAIL, label='修復', x=55, y=10, width=13, height=14),
                  B(id='g', kind=sl.BLOCK_LOCAL_DETAIL, label='主梁', x=55, y=30, width=11, height=9.6, ref=4),
                  B(id='q', kind=sl.BLOCK_QTY_TABLE, label='表', x=25, y=25, width=17, height=9)]
    c.set_bridge_context(bridge_name=name, full_width_m=9, span_length_m=20, span_count=3, photos=[], saved_plan=lay)
    c.set_cad_preview_source(data=None, excel_values=BRIDGE, annotations=[])
    c.refresh_cad_preview()


def _select(c, i):
    c._selected_id = i
    c._sync_block_inspector()
    return c.block_title_edit.text()


def _type(c, text):
    c.block_title_edit.setText(text)
    c._on_block_title_edited()


def _drawn(c, i):
    cad_export.build_preview_dxf_doc(None, '甲橋', BRIDGE, scale=100, annotations=[], layout_plan=c.plan())
    return cad_export.drawn_titles()[i]


def test_field_shows_default_without_saving_it(lc):
    for i in 'ursdgq':
        t = _select(lc, i)
        assert t and t == _drawn(lc, i), i
        lc._on_block_title_edited()                     # 點進去再離開，沒有修改
    assert all(not b.custom_title for b in lc.plan().blocks) and not lc.plan().detail_texts


@pytest.mark.parametrize('i', ['u', 's', 'g', 'd'])
def test_edit_then_clear_or_restore(lc, i):
    default = _select(lc, i)
    _type(lc, default + '(修正)')
    lc.refresh_cad_preview()
    assert _select(lc, i) == default + '(修正)' == _drawn(lc, i)
    _type(lc, '')
    assert lc.block_title_edit.text() == default and _drawn(lc, i) == default
    _type(lc, '甲')
    _type(lc, default)                                  # 改回與預設相同
    blk = next(b for b in lc.plan().blocks if b.id == i)
    assert blk.custom_title == '' and _drawn(lc, i) == default


def test_saved_custom_title_can_return_to_default(lc):
    """開檔時已是自訂圖名（還沒看過預設）：清空後重畫即帶入預設。"""
    default = _select(lc, 'u')
    lc._default_titles.clear()
    lc.plan().blocks[0].custom_title = '自訂'
    lc.refresh_cad_preview()
    assert _select(lc, 'u') == '自訂'
    _type(lc, '')
    lc.refresh_cad_preview()
    assert lc.block_title_edit.text() == default


def test_default_follows_the_bridge_and_typing_is_not_overwritten(lc):
    old = _select(lc, 'u')
    lc.block_title_edit.setText('打字中')
    lc.block_title_edit.setModified(True)
    lc.refresh_cad_preview()
    assert lc.block_title_edit.text() == '打字中'
    _load(lc, '乙橋')
    new = _select(lc, 'u')
    assert new == old.replace('甲橋', '乙橋')
