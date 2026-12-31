"""v8.50.001：圖塊外框高度依實際畫出的內容。"""
from __future__ import annotations

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.page_check import bbox_of, collect_pages

from .test_v480 import BRIDGE

CTX = dict(full_width_m=9, span_length_m=20, span_count=3, girder_height_m=1.2, pier_height_m=3.5)


def _place(kind, ref=1, ctx=None, anns=(), **plan_kw):
    item = next(i for i in layout_catalog.drawing_catalog(3, [], []) if i.kind == kind and i.ref == ref)
    lay = sl.SheetLayoutPlan(**plan_kw)
    b = layout_catalog.place_drawing(lay, item, 0, context={**CTX, **(ctx or {})})
    return lay, b, _above(lay, b, anns)


def _above(lay, b, anns=()):
    doc, act = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=lay.scale, annotations=list(anns), layout_plan=lay)
    return b.y + b.effective_size()[1] - bbox_of(collect_pages(doc, act)[0][b.id])[3]


@pytest.mark.parametrize('kind,ref,ctx,kw', [
    (sl.BLOCK_SECTION_ABUT, 2, {'pier_height_m': 8.0}, {'section_show_railing': False}), (sl.BLOCK_SECTION_ABUT, 1, {}, {}),
    (sl.BLOCK_PLAN_UPPER, 1, {'span_length_m': 25}, {}), (sl.BLOCK_PLAN_LOWER, 1, {'span_length_m': 12}, {}),
    (sl.BLOCK_PIER, 1, {}, {}), (sl.BLOCK_ABUT_ELEV, 1, {}, {}), (sl.BLOCK_SIDE_LEFT, 1, {}, {'side_show_railing': False})])
def test_box_reaches_just_above_the_drawing(kind, ref, ctx, kw):
    lay, b, above = _place(kind, ref, ctx, **kw)
    assert above == pytest.approx(0.4, abs=0.12)
    assert 'fit_top' not in b.to_dict() and b.effective_size() == b.effective_size()
    h = b.effective_size()[1]
    assert _above(lay, b) == pytest.approx(above, abs=1e-6) and b.effective_size()[1] == h      # 重畫結果相同


def test_scale_and_neighbouring_callouts():
    lay, b, _a = _place(sl.BLOCK_SIDE_LEFT)
    h = b.effective_size()[1]
    b.custom_scale = 0.5
    assert b.effective_size()[1] == pytest.approx(h / 2, abs=0.02)          # 重畫前先等比例
    assert _above(lay, b) == pytest.approx(0.4, abs=0.12)
    ann = DefectAnnotation(id='a', view='plan', span_index=1, x=4.0, y=18.5, width=1, height=1, target_no='No.1')
    lay, b, above = _place(sl.BLOCK_PLAN_LOWER, anns=[ann])
    assert 0.3 < above < 0.6                                                # 旁邊的說明也包在內
    plain = _place(sl.BLOCK_PLAN_LOWER)[1].effective_size()[1]
    ann.leader_dy = 11.0
    ann.leader_line = {'v_pin': 1.0}
    assert _place(sl.BLOCK_PLAN_LOWER, anns=[ann])[1].effective_size()[1] < plain + 1.0        # 拖到遠處的說明不把框撐大


def test_new_abutment_drawing_uses_its_own_clearance():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    c._context.update(CTX, pier_height_m=9.0)
    size = lambda: layout_catalog.block_size_for(sl.BLOCK_SECTION_ABUT, k=1.0, **{k: v for k, v in c._place_context().items()        # noqa: E731
                                                                     if k in (*CTX, 'clearance_m')})[1]
    tall = size()
    c.set_abutment_depth(2.0)
    assert tall - size() == pytest.approx(7.0)
    c.deleteLater()


def test_abutment_box_width_follows_the_notes():
    """v8.50.002：橋台立面圖的寬度包到引線說明右緣；沒有說明時只包圖形。"""
    from bridgerepair.core.cad import _state
    ctx = {'callout_kinds': (sl.BLOCK_SECTION_ABUT,)}
    ann = DefectAnnotation(id='a', view='section', x=6, y=0.2, width=0.6, height=0.6, target_no='No.3', output_group='A2', method='清理')
    _lay, b, _a = _place(sl.BLOCK_SECTION_ABUT, 2, ctx, anns=[ann])
    rec = _state.CALLOUTS_OUT[0]
    assert b.effective_size()[0] == pytest.approx(rec['rect'][2] - b.x + 0.3, abs=0.02) and b.effective_size()[0] < b.width - 1
    _lay, b, _a = _place(sl.BLOCK_SECTION_ABUT, 2, ctx)
    assert b.effective_size()[0] == pytest.approx(9 + 3.2)


def test_export_dialog_does_not_open_folder_by_default(monkeypatch):
    pytest.importorskip('PySide6.QtWidgets')
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QWidget

    from bridgerepair.ui.cad_export_actions import CadExportActionsMixin
    QApplication.instance() or QApplication([])
    seen = {}

    class Win(CadExportActionsMixin, QWidget):
        current, data, settings = SimpleNamespace(name='橋'), None, SimpleNamespace(sheets_per_dwg=6)
        overview_panel = SimpleNamespace(section_diagram=SimpleNamespace(sheet_layout=lambda: None))

    monkeypatch.setattr(QDialog, 'exec', lambda dlg: seen.update({c.text(): c.isChecked() for c in dlg.findChildren(QCheckBox)}) or 0)
    Win().export_zwcad_dialog()
    assert [on for t, on in seen.items() if '自動開啟' in t] == [False] and sum(seen.values()) == 2


@pytest.mark.parametrize('flow', ['L2R', 'T2B'])
@pytest.mark.parametrize('rotation', [0, 90])
def test_flow_text_and_river_name_share_one_height(flow, rotation):
    """v8.50.003：水流方向與河川名稱字高相同。"""
    lay = sl.SheetLayoutPlan()
    item = next(i for i in layout_catalog.drawing_catalog(3, [], []) if i.kind == sl.BLOCK_PLAN_UPPER)
    layout_catalog.place_drawing(lay, item, 0, context=CTX, rotation=rotation)
    doc, _act = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'crossover': '有才寮大排'}, scale=100, annotations=[], layout_plan=lay,
                                                 flow_direction_upper=flow)
    high = {e.dxf.text: e.dxf.height for e in doc.modelspace().query('TEXT') if e.dxf.text in ('水流方向', '有才寮大排')}
    assert len(high) == 2 and len(set(high.values())) == 1
