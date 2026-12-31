"""v6.90.001：側面缺失群組的維修位置以整則引線編修（斷句、改寫），不重複列出，各筆里程標籤不變。"""
from __future__ import annotations

import pytest

from .test_v480 import _bottoms, _dialog, _plan, _side, sd  # noqa: F401
from .test_v650001 import _both

from bridgerepair.core.annotations import DefectAnnotation, load_annotations, save_annotations, side_ann_tag
from bridgerepair.core.annotation_wraps import side_notes_for_plan
from bridgerepair.core.cad_export import format_group_callout


def _loc(anns):
    group = [a for a in anns if a.view == 'plan'] + side_notes_for_plan(anns, 3, _plan())
    txt = format_group_callout(group, 9.0)
    return txt[txt.index('維修位置:') + 5:txt.index('\n劣化類型')]


AUTO = _loc(_both())


def _edit(sd, monkeypatch, ann_id, text, **kw):  # noqa: F811
    from bridgerepair.ui import annotation_actions as aa
    seen = {}

    def fake_exec(dlg):
        seen['before'] = dlg.loc_edit.text()
        if text is not None:
            dlg.loc_edit.setText(text)
        for k, v in kw.items():
            getattr(dlg, k)(dlg)
        seen['preview'] = dlg.preview.toPlainText()
        return True
    monkeypatch.setattr(aa.AnnotationNoteDialog, 'exec', fake_exec)
    sd.open_note_dialog(ann_id)
    return seen


@pytest.mark.parametrize('i', (0, 1, 2))
def test_dialog_shows_whole_callout(i):
    dlg = _dialog(_both(), i)
    assert dlg.loc_edit.text() == AUTO and AUTO.count('、') == 2 and 'R~' in AUTO
    assert dlg.whole_location() == {} and dlg.result_annotation().callout_loc == {}
    dlg.loc_edit.setText(AUTO.replace('、', '、\n', 1))
    assert f'維修位置:{AUTO.replace("、", "、" + chr(10), 1)}\n劣化類型' in dlg.preview.toPlainText()        # 不重複


def test_break_then_move_then_custom(sd, monkeypatch, tmp_path):  # noqa: F811
    sd.set_annotations(_both(output_group='3G1'))
    broken = AUTO.replace('、', '、\n', 1)
    seen = _edit(sd, monkeypatch, 'L2', broken)
    anns = sd._annotations
    assert seen['before'] == AUTO and _loc(anns) == broken and [a.location_text for a in anns] == ['', '', '']
    assert side_ann_tag(anns[0], 20.0) == 'No.2 3G1-0.7L~2.2L'                    # 側視圖標籤仍是自己的里程
    save_annotations(tmp_path, anns)
    assert _loc(load_annotations(tmp_path)) == broken
    assert _edit(sd, monkeypatch, 'R1', None)['before'] == broken and _loc(sd._annotations) == broken
    anns = sd._annotations
    anns[1].x = 6.0
    assert _loc(anns) == AUTO.replace('4L~5L', '6L~7L')                           # 只加斷句：位置移動後自動更新
    _edit(sd, monkeypatch, 'L1', '3G1、3G4側面')
    anns = sd._annotations
    assert _loc(anns) == '3G1、3G4側面'
    anns.append(_side('L9', x=10.0, width=2.0))
    assert _loc(anns) == '3G1、3G4側面、3G1-10L~12L'                                # 之後新增的補在後面
    sd._annotations = [a for a in anns if a.id != 'L9']
    _edit(sd, monkeypatch, 'L1', '')
    assert all(a.callout_loc == {} for a in sd._annotations)


def test_renumbered_annotation_drops_group_text(sd, monkeypatch):  # noqa: F811
    sd.set_annotations(_both())
    _edit(sd, monkeypatch, 'L1', '側面多處')
    anns = sd._annotations
    anns[0].target_no = 'No.7'
    assert _loc([anns[0]]) == '3G1-0.7L~2.2L' and _loc(anns[1:]) == '側面多處'


def test_group_with_plan_annotations(sd, monkeypatch):  # noqa: F811
    sd.set_annotations([*_bottoms(_plan()), _side()])
    auto = '3G1-4~6、9~11、20L'
    assert _edit(sd, monkeypatch, 'S1', '3G1-4~6、\n9~11、20L')['before'] == auto
    assert _loc(sd._annotations) == '3G1-4~6、\n9~11、20L' and [a.location_text for a in sd._annotations] == ['', '', '']
    assert _edit(sd, monkeypatch, 'A1', '3G1底面及側面')['before'] == '3G1-4~6、\n9~11、20L'      # 從平面圖開啟也是同一份文字
    assert _loc(sd._annotations) == '3G1底面及側面'


def test_old_whole_text_in_one_annotation_is_not_repeated(sd, monkeypatch):  # noqa: F811
    anns = _both()
    anns[0].location_text = AUTO.replace('、', '、\n', 1)                          # v6.90 以前把整組位置填在單筆
    assert _loc(anns) == AUTO and side_ann_tag(anns[0], 20.0) == 'No.2 3G1-0.7L~2.2L'
    sd.set_annotations(anns)
    _edit(sd, monkeypatch, 'L1', None)
    assert sd._annotations[0].location_text == ''


def test_bad_saved_value_is_ignored():
    for raw in (None, 'x', {}, {'text': ' '}):
        assert DefectAnnotation.from_dict({'callout_loc': raw}).callout_loc == {}
    assert 'callout_loc' not in _side().to_cad_dict()
