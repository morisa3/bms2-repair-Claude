"""v9.00.001：「重繪實圖」要看得出結果，失敗時要說明原因。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog

from .test_v900 import BASE


@pytest.fixture
def composer():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    c = SheetLayoutComposer()
    c.set_bridge_context(bridge_name='橋', full_width_m=8.6, span_length_m=20, span_count=3, photos=[])
    yield c
    c.close()


def test_button_redraws_and_says_so(composer):
    c = composer
    c.refresh_cad_btn.click()
    assert '尚無資料' in c.refresh_cad_btn.text()
    c.set_cad_preview_source(excel_values=BASE, annotations=[])
    c.refresh_cad_btn.click()
    assert c.canvas._live_cad_enabled and '已重繪' in c.refresh_cad_btn.text()
    c._redraw_timer.timeout.emit()
    assert '重繪實圖' in c.refresh_cad_btn.text()


def test_failure_is_reported_not_shown_as_ok(composer, monkeypatch):
    c = composer
    c.set_cad_preview_source(excel_values=BASE, annotations=[])

    def boom(*_a, **_k):
        raise ValueError('測試用錯誤')
    with monkeypatch.context() as m:
        m.setattr(cad_export, 'build_preview_dxf_doc', boom)
        c.refresh_cad_btn.click()
        assert '無法重繪' in c.refresh_cad_btn.text()
        assert '測試用錯誤' in c.status_lbl.text() and '✓' not in c.status_lbl.text()
    c.refresh_cad_btn.click()
    assert '重繪失敗' not in c.status_lbl.text() and c.canvas._live_cad_enabled


def test_same_drawing_twice_in_a_layout_still_draws():
    lay = layout_catalog.build_default_layout(full_width_m=8.6, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id=i, kind=sl.BLOCK_PIER_LEFT, label='圖', x=x, y=10, width=14, height=14, ref=1, custom_scale=1.5) for i, x in (('a', 5), ('b', 35))]
    doc, _act = cad_export.build_preview_dxf_doc(None, '橋', BASE, scale=100, annotations=[], layout_plan=lay)
    names = [e.dxf.name for e in doc.modelspace() if e.dxftype() == 'INSERT' and 'PIER_P1L' in e.dxf.name]
    assert len(names) == 2 and len(set(names)) == 2
