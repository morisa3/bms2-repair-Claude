"""v6.80：缺失樣態與維修工法編輯頁（自訂樣態、劣化類型清單、隨標註存檔的定義）。"""
from __future__ import annotations

import pytest

from .test_v480 import sd  # noqa: F401

from bridgerepair.core import annotations as an
from bridgerepair.core.annotations import DefectAnnotation, load_annotations, save_annotations
from bridgerepair.core.cad.callout_text import format_group_callout
from bridgerepair.core.qty_table import build_repair_qty_rows

PEEL = {'key': '塗裝剝落', 'name': '塗裝剝落', 'unit': 'm2'}


def _forget(*keys):
    """清掉測試定義的樣態（等同換一台沒有設定的電腦）。"""
    an.set_user_repair_options([], {}, {})
    for k in [k for k in an.REPAIR_TYPES if k not in an.BUILTIN_REPAIR_TYPES]:
        del an.REPAIR_TYPES[k], an.DEFAULT_TEXTS[k]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from bridgerepair.ui.settings import Settings
    monkeypatch.setattr(Settings, 'save', lambda self, *a, **k: None)
    _forget()
    yield
    _forget()


def _dialog(kind=''):
    from PySide6.QtWidgets import QApplication
    from bridgerepair.ui.repair_type_dialog import RepairTypeDialog
    QApplication.instance() or QApplication([])
    return RepairTypeDialog(kind)


def test_custom_type_texts_quantity_and_summary():
    an.set_user_repair_options([PEEL], {'塗裝剝落': ['鋼構塗裝剝落', '塗裝粉化']}, {'塗裝剝落': ['除銹後重新塗裝，詳圖A']})
    a = DefectAnnotation(id='1', view='plan', target_no='No.1', width=2.0, height=1.5, component_code='1G1', repair_type='塗裝剝落')
    assert a.unit == 'm2' and a.texts() == ('鋼構塗裝剝落', '除銹後重新塗裝，詳圖A')
    txt = format_group_callout([a], 9.0)
    assert '劣化類型:鋼構塗裝剝落' in txt and '維修工法:除銹後重新塗裝，詳圖A' in txt and '3.00m²' in txt
    assert '塗裝剝落 1 處' in an.summary_text([a])
    row, = build_repair_qty_rows([a])
    assert (row.repair_type, row.item_name, row.qty) == ('塗裝剝落', '除銹後重新塗裝', 3.0)


def test_definition_travels_with_annotations(tmp_path):
    an.set_user_repair_options([{**PEEL, 'name': '塗裝'}], {}, {'塗裝剝落': ['重新塗裝']})
    save_annotations(tmp_path, [DefectAnnotation(id='1', repair_type='塗裝剝落'), DefectAnnotation(id='2')])
    _forget()
    items = load_annotations(tmp_path)
    assert [a.repair_type for a in items] == ['塗裝剝落', an.REPAIR_TYPE_REBAR]
    assert items[0].texts() == ('塗裝', '重新塗裝') and ('塗裝剝落', 'm2', '塗裝') in an.menu_repair_types()
    assert 'repair_type_def' not in items[1].to_cad_dict()
    # 編輯頁列出標註檔帶入的樣態，儲存後成為自己的設定
    types, dets, meths = _dialog().result_options()
    assert types == [{'key': '塗裝剝落', 'name': '塗裝', 'unit': 'm2'}] and (dets, meths) == ({}, {'塗裝剝落': ['重新塗裝']})


def test_removed_type_keeps_existing_annotations():
    an.set_user_repair_options([PEEL], {}, {})
    a = DefectAnnotation(id='1', repair_type='塗裝剝落')
    an.set_user_repair_options([], {}, {})
    assert '塗裝剝落' not in [k for k, *_ in an.menu_repair_types()]
    assert an.normalize_repair_type(a.repair_type) == '塗裝剝落' and DefectAnnotation.from_dict(a.to_cad_dict()).repair_type == '塗裝剝落'


def test_bad_settings_are_ignored():
    clean = an.set_user_repair_options([None, {}, {'key': an.REPAIR_TYPE_REBAR}, {'key': 'X', 'unit': '?'}, {'key': 'X'}], {'nope': ['a'], 'X': 'b'}, None)
    assert clean == ([{'key': 'X', 'name': 'X', 'unit': 'm2'}], {}, {})


def test_dialog_add_rename_delete_and_validate():
    d = _dialog(an.REPAIR_TYPE_VEG)
    assert d.name_edit.text() == '木本植生' and not d.name_edit.isEnabled() and not d.del_btn.isEnabled()
    d.det_edit.setPlainText('雜草\n木本植物生長')
    d.add_type()
    assert d.name_edit.isEnabled() and d.name_edit.text() == '新樣態'
    d.name_edit.setText('混凝土裂縫')
    assert '重複' in d.problem()
    d.name_edit.setText('')
    assert '空白' in d.problem()
    d.name_edit.setText('支承鏽蝕')
    d.unit_box.setCurrentIndex(d.unit_box.findData('處'))
    d.meth_edit.setPlainText('除銹塗裝\n更換支承\n除銹塗裝')
    d.add_type()
    d.delete_type()
    assert d.problem() == ''
    types, dets, meths = d.result_options()
    assert types == [{'key': '支承鏽蝕', 'name': '支承鏽蝕', 'unit': '處'}]
    assert dets == {an.REPAIR_TYPE_VEG: ['雜草', '木本植物生長']} and meths == {'支承鏽蝕': ['除銹塗裝', '更換支承']}
    an.set_user_repair_options(types, dets, meths)
    d2 = _dialog('支承鏽蝕')                                     # 改名：鍵不變，舊標註仍對得到
    d2.name_edit.setText('支承損傷')
    d2.add_type()
    d2.name_edit.setText('支承鏽蝕')
    keys = [t['key'] for t in d2.result_options()[0]]
    assert keys == ['支承鏽蝕', '支承鏽蝕(2)']


def test_saved_types_reach_toolbar_and_note_dialog(sd):  # noqa: F811
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    from bridgerepair.ui.repair_type_dialog import save_repair_options
    sd.set_annotations([])
    save_repair_options([PEEL], {'塗裝剝落': ['鋼構塗裝剝落', '塗裝粉化']}, {'塗裝剝落': ['重新塗裝']})
    for box in (sd.ann_type_box, sd.ann_kind_box):
        assert box.findData('塗裝剝落') >= 0
    sd.ann_type_box.setCurrentIndex(sd.ann_type_box.findData('塗裝剝落'))
    sd.ann_add_btn.click()
    a = sd.annotations()[-1]
    assert a.repair_type == '塗裝剝落' and sd.ann_kind_box.currentData() == '塗裝剝落'
    note = AnnotationNoteDialog(a)
    assert note.kind_box.currentText() == '塗裝剝落' and note.det_preset_box.isVisibleTo(note)
    note.det_preset_box.setCurrentIndex(2)
    note._apply_det_preset(2)
    assert note.result_annotation().deterioration == '塗裝粉化'
    save_repair_options([], {}, {})                              # 移除後選單沒有，但這筆標註仍顯示原樣態
    assert sd.ann_type_box.findData('塗裝剝落') < 0 and sd.annotations()[-1].repair_type == '塗裝剝落'
    assert sd.ann_kind_box.currentText() == '塗裝剝落' and AnnotationNoteDialog(a).kind_box.currentData() == '塗裝剝落'
