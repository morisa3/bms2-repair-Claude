"""v6.70：全部缺失清單（跨圖面列出、多選刪除、前往圖面）。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .test_v660 import sd  # noqa: F401

from bridgerepair.core.annotations import DefectAnnotation as A


def _items():
    k = {'width': .5, 'height': .4, 'x': 1.0, 'y': .3}
    return [A(id='a', view='plan', span_index=1, target_no='No.10', component_code='1G1', **k),
            A(id='b', view='plan_upper', span_index=2, target_no='No.2', component_code='S2橋面', **k),
            A(id='c', view='section', output_group='A2', target_no='No.1', component_code='2G1', **k),
            A(id='d', view='pier_back', span_index=1, target_no='No.3', component_code='P1帽梁', **k),
            A(id='e', view='side_right', span_index=2, target_no='No.4', component_code='2G4', **k),
            A(id='f', view='side_left', span_index=1, target_no='No.5', component_code='1G2', output_group='1G2', **k),
            A(id='g', view='section', target_no='No.6', component_code='G1', **k)]


@pytest.fixture
def w(sd):  # noqa: F811
    sd.setParent(None)
    sd.resize(1300, 900)
    sd.show()
    sd.set_annotations(_items(), diagram_state={})
    sd.set_annotate_mode(True)
    sd.ann_list_btn.click()
    QApplication.processEvents()
    return sd


def _rows(w):
    t = w.ann_list.tree
    return [t.topLevelItem(i) for i in range(t.topLevelItemCount())]


def _id(it):
    return it.data(0, Qt.ItemDataRole.UserRole)


def test_lists_every_drawing_in_number_order(w):
    assert w.ann_list.isVisible()
    assert [r.text(0) for r in _rows(w)] == ['No.1', 'No.2', 'No.3', 'No.4', 'No.5', 'No.6', 'No.10']
    assert {_id(r): r.text(1) for r in _rows(w)} == {
        'a': 'S1 下構平面圖', 'b': 'S2 上構平面圖', 'c': 'A2 橋台立面圖', 'd': 'P1 橋墩立面圖（背面）',
        'e': 'S2 右側視圖', 'f': 'S1 左側視圖', 'g': '橫斷面圖'}
    assert next(r for r in _rows(w) if _id(r) == 'a').text(2) == '1G1-0.3~0.7'


def test_delete_across_drawings_and_undo(w):
    got = []
    w.annotations_changed.connect(got.append)
    tab = w.diagram_tabs.currentIndex()
    for r in _rows(w):
        r.setSelected(_id(r) in ('b', 'd', 'e'))
    assert w.ann_list.delete_btn.text() == '刪除選取（3）' and not w.ann_list.goto_btn.isEnabled()
    w.ann_list.delete_btn.click()
    assert [a.id for a in w.annotations()] == ['a', 'c', 'f', 'g'] == [a.id for a in got[-1]]
    assert len(_rows(w)) == 4 and w.diagram_tabs.currentIndex() == tab
    w.undo_annotations()
    assert len(w.annotations()) == 7 == len(_rows(w))
    r = _rows(w)[0]
    w.ann_list.tree.setCurrentItem(r)
    w.ann_list.tree.setFocus()
    w.activateWindow()
    QApplication.processEvents()
    QTest.keyClick(w.ann_list.tree, Qt.Key.Key_Delete)
    assert 'c' not in [a.id for a in w.annotations()] and len(w.annotations()) == 6      # 只刪清單選取的那一筆


def test_goto_every_drawing(w):
    for a in _items():
        w.goto_annotation(a.id)
        QApplication.processEvents()
        assert w._current_view_kind() == a.view, a.id
        assert w._selected_ann_id == a.id and a.id in {x.id for x in w._current_view_items()}, a.id
        assert w.ann_list.isVisible()
