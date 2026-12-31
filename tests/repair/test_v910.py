"""v9.10：微調後的圖塊可還原成預設。"""
from __future__ import annotations

import time

import pytest

from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation

from .test_v900 import BASE


@pytest.fixture
def diagram():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    from bridgerepair.ui.diagram_tabs import TAB_LAYOUT
    lay = layout_catalog.build_default_layout(full_width_m=8.6, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id='pier', kind=sl.BLOCK_PIER, label='墩', x=3, y=8, width=20, height=12, ref=1, custom_scale=1.5),
                  sl.LayoutBlock(id='pier_left', kind=sl.BLOCK_PIER_LEFT, label='側', x=45, y=8, width=12, height=12, ref=1)]
    ann = DefectAnnotation(id='a', view='pier', span_index=1, x=1, y=3.6, width=0.6, height=0.4, target_no='No.1', component_code='P1帽梁')
    w = SectionDiagramWidget()
    w.set_annotations([ann])
    c = w.layout_composer
    c.set_bridge_context(bridge_name='橋', full_width_m=8.6, span_length_m=20, span_count=3, photos=[], saved_plan=lay)
    c.set_cad_preview_source(excel_values=BASE, annotations=w._annotations)
    w.resize(1500, 900)
    w.show_tab(TAB_LAYOUT)
    w.show()
    _settle(app)
    yield w, c, app
    w.close()


def _settle(app):
    for _ in range(4):
        time.sleep(0.07)
        app.processEvents()


def _block(c, bid):
    return next(b for b in c.plan().blocks if b.id == bid)


def _select(c, bid):
    c.block_box.setCurrentIndex(c.block_box.findData(bid))


def _tweak(w, c, app):
    _block(c, 'pier').set_tweak('title', dx=2.0, dy=1.0)
    _block(c, 'pier_left').set_tweak('graphic', dx=1.0)
    c._tweak_changed(_block(c, 'pier'))
    _settle(app)
    c._on_callout_moved(c.canvas._callouts[0], 3.0, 1.0)
    _settle(app)
    assert w._annotations[0].leader_dx


def test_restore_one_block(diagram):
    w, c, app = diagram
    _select(c, 'pier')
    assert [a.isEnabled() for a in c._restore_menu().actions()[:3]] == [False, True, False]      # 只有比例改過
    _tweak(w, c, app)
    pos = _block(c, 'pier').x, _block(c, 'pier').y
    c._restore_menu().actions()[0].trigger()
    _settle(app)
    b = _block(c, 'pier')
    assert not b.tweaks and b.custom_scale == 1.5 and (b.x, b.y) == pos
    assert not w._annotations[0].leader_dx and not c._moved_leaders([b])
    assert _block(c, 'pier_left').tweaks                                                          # 其他圖塊不動
    c.undo()
    c.undo()
    assert _block(c, 'pier').tweaks and w._annotations[0].leader_dx


def test_restore_scale_and_page(diagram):
    w, c, app = diagram
    _select(c, 'pier')
    _tweak(w, c, app)
    c._restore_menu().actions()[2].trigger()
    assert not _block(c, 'pier').tweaks and not _block(c, 'pier_left').tweaks and _block(c, 'pier').custom_scale == 1.5
    c._restore_menu().actions()[1].trigger()
    assert _block(c, 'pier').custom_scale == 1.0 and c.block_scale_spin.value() == 1.0
    assert not any(a.isEnabled() for a in c._restore_menu().actions()[:3])


def test_long_plan_keeps_its_initial_length_ratio():
    assert layout_catalog.default_scale_y(sl.BLOCK_PLAN_LOWER_ALL, 84.0, 1.0) == 0.5
    assert layout_catalog.default_scale_y(sl.BLOCK_PLAN_LOWER, 84.0, 1.0) == 1.0
