"""v7.90.001：維修位置第一行前可換行；單獨一筆的側面缺失也保留換行。"""
from __future__ import annotations

from dataclasses import replace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication

from .test_v480 import BRIDGE, _plan

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, trim_location
from bridgerepair.core.cad.callout_text import format_group_callout, format_rebar_callout_mtext
from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog


def _ann(i, view, code, no='No.1', **kw):
    return DefectAnnotation(id=i, view=view, span_index=3, x=3.0, y=5.0, width=1.5, height=0.5, target_no=no, component_code=code, **kw)


CASES = {
    'plan': [_ann('a', 'plan', '3G2')],
    'plan_custom': [_ann('a', 'plan', '3G2', location_text='第三跨主梁')],
    'plan_group': [_ann('a', 'plan', '3G2'), replace(_ann('b', 'plan', '3G3'), y=9.0)],
    'side': [_ann('a', 'side_left', '3G1')],
    'side_group': [_ann('a', 'side_left', '3G1'), replace(_ann('b', 'side_left', '3G1'), x=9.0)],
}


def _dlg(anns):
    return AnnotationNoteDialog(anns[0], siblings=anns, ref_width_m=20.0 if anns[0].view != 'plan' else 9.0, plan_model=_plan())


def _exported(anns):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='', x=5, y=12, width=25.6, height=25.8, ref=3)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    return next(e.plain_text() for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.1'))


@pytest.mark.parametrize('name', CASES)
def test_break_before_first_line_is_kept(name):
    _app = QApplication.instance() or QApplication([])
    anns = CASES[name]
    d = _dlg(anns)
    text = d.loc_edit.text()
    assert text and not text.startswith('\n')
    d.loc_edit.setText('\n' + text)
    out = d.result_annotation()
    whole = d.whole_location()
    saved = [DefectAnnotation.from_dict(a.to_cad_dict(9.0)) for a in [out, *(replace(a, callout_loc=dict(whole)) if whole is not None else a for a in anns[1:])]]
    lines = _exported(saved).split('\n')
    assert lines[1] == '維修位置:' and lines[2].startswith(text.split('、')[0][:4])
    # 再次開啟仍看得到換行；刪掉後恢復自動更新
    again = _dlg(saved)
    assert again.loc_edit.text() == '\n' + text
    again.loc_edit.setText(text)
    back = again.result_annotation()
    assert not back.callout_loc and '\n' not in back.location_text
    d.deleteLater()
    again.deleteLater()


def test_break_inside_single_side_defect():
    _app = QApplication.instance() or QApplication([])
    d = _dlg(CASES['side'])
    d.loc_edit.setText('3G1左側\n靠P2端')
    out = d.result_annotation()
    assert '維修位置:3G1左側\n靠P2端\n' in _exported([out])
    d.deleteLater()


def test_moved_defect_drops_break_only_text():
    a = _ann('a', 'plan', '3G2', location_text='\n3G2-5~5.5', location_auto='3G2-5~5.5')
    assert '維修位置:\n3G2-5~5.5' in format_group_callout([a], 9.0)
    assert '維修位置:3G2-7~7.5' in format_group_callout([replace(a, y=7.0)], 9.0)


def test_trim_location():
    assert [trim_location(t) for t in ('a ', ' a', '\n a\n', ' \n\na\nb', '\n', '')] == ['a', 'a', '\na', '\na\nb', '', '']
    assert '維修位置:\nS1' in format_rebar_callout_mtext(_ann('a', 'plan', '3G2', location_text='\nS1'), 9.0)
