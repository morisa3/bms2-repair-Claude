"""v6.50.001：純側面群組的備註視窗（左右兩側一起預覽、同步），與預設工法選單不擠壓輸入框。"""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication

from .test_v480 import _dialog, _plan, _side, sd  # noqa: F401

from bridgerepair.core.annotation_wraps import side_notes_for_plan
from bridgerepair.core.cad_export import format_group_callout


def _both(**kw):
    last = _plan().girders[-1].code
    return [_side('L1', x=0.7, width=1.5, **kw), _side('L2', x=4.0, width=1.0, **kw),
            replace(_side('R1', x=16.5, width=3.0, **kw), view='side_right', component_code=last)]


@pytest.mark.parametrize('i', (0, 1, 2))
def test_pure_side_group_preview_matches_drawing(i):
    anns = _both()
    dlg = _dialog(anns, i)
    want = format_group_callout(side_notes_for_plan(anns, 3, _plan()), 9.0)
    assert dlg.preview.toPlainText() == want and 'L~' in want and 'R~' in want
    assert '共 3 筆' in dlg.sync_group_cb.text()
    r = dlg.result_annotation()
    assert (r.location_text, r.deterioration, r.method) == ('', '', '')


def test_sync_reaches_other_side(sd, monkeypatch):  # noqa: F811
    from bridgerepair.ui import annotation_actions as aa
    sd.set_annotations(_both(output_group='3G1'))
    codes = [a.component_code for a in sd._annotations]
    seen = []

    def fake_exec(dlg):
        dlg.det_edit.setText('剝落')
        dlg.meth_edit.setText('甲工法')
        dlg.note_edit.setPlainText('備註甲')
        seen.append(dlg.preview.toPlainText())
        return True
    monkeypatch.setattr(aa.AnnotationNoteDialog, 'exec', fake_exec)
    sd.open_note_dialog('L2')
    anns = sd._annotations
    assert {(a.deterioration, a.method, a.note) for a in anns} == {('剝落', '甲工法', '備註甲')}
    assert [a.location_text for a in anns] == ['', '', ''] and [a.component_code for a in anns] == codes
    assert seen[0] == format_group_callout(side_notes_for_plan(anns, 3, sd._plan_model), 9.0)


def test_import_keeps_side_mileage():
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    anns = _both()
    dlg = AnnotationNoteDialog(anns[0], siblings=anns, ref_width_m=20.0, plan_model=_plan(),
                               photos=[{'filename': 'a.jpg', 'caption': 'No.3 3G1-主梁混凝土剝落鋼筋外露'}])
    loc = dlg.loc_edit.text()
    dlg.src_box.setCurrentIndex(1)
    dlg.src_btn.click()
    assert dlg.loc_edit.text() == loc and loc.startswith('3G1-0.7L~2.2L、4L~5L、') and '剝落' in dlg.det_edit.text()


def test_method_editor_not_squeezed():
    dlg = _dialog(_both())
    dlg.meth_preset_box.addItem('很長的預設工法' * 12)
    dlg.show()
    QApplication.processEvents()
    assert abs(dlg.meth_edit.width() - dlg.det_edit.width()) <= 2
    for b in (dlg.photo_clear_btn, dlg.meth_edit_presets_btn):
        assert b.width() >= b.sizeHint().width()
    dlg.close()
