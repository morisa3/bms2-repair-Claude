"""v4.80：側視圖可直接標註側面缺失（新增、複製彎折、點選構件），引線說明集中在平面圖。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, girder_side_location, load_annotations, save_annotations
from bridgerepair.core.annotation_wraps import side_notes_for_plan
from bridgerepair.core.cad.callout_text import format_group_callout
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model

BRIDGE = {'spans': '3', 'length': '60', 'distribution': '3@20', 'full_width': '9', 'width_min': '8', 'girder_type': 'T型梁', 'girder_count': '4',
          'girder_height': '1.7', 'girder_width': '0.4', 'cantilever_width': '0.9', 'deck': '0.2', 'railing': '0.85'}


def _plan(span=3):
    return compute_deck_plan_model(compute_section_model(BRIDGE), None, span_index=span, span_count=3, span_lengths=[20.0] * 3)


def _bottoms(pm, code='3G1'):
    g = next(g for g in pm.girders if g.code == code)
    return [DefectAnnotation(id=i, view='plan', span_index=3, x=g.x_left, y=y, width=round(g.width, 2), height=2.0, target_no='No.2',
                             component_code=code, wrap_left_m=0.18) for i, y in (('A1', 4.0), ('A2', 9.0))]


def _side(i='S1', view='side_left', **kw):
    kw = {'x': 19.6, 'y': 0.0, 'width': 0.6, 'height': 0.18, 'component_code': '3G1', **kw}
    return DefectAnnotation(id=i, view=view, span_index=3, target_no='No.2', **kw)


@pytest.fixture
def sd():
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    app = QApplication.instance() or QApplication([])
    w = SectionDiagramWidget()
    w.set_model(compute_section_model(BRIDGE))
    w.set_plan_model(_plan(), span_lengths=[20.0] * 3)
    w.set_sheet_layout_context(bridge_name='測試橋', full_width_m=9.0, span_length_m=20.0)
    w.resize(1300, 850)
    w.show()
    app.processEvents()
    yield w
    w.deleteLater()


def test_side_location_text_counts_from_a1():
    assert girder_side_location('3G1', 4, 6, 'L') == '3G1-4L~6L'
    assert girder_side_location('3G1', 19.6, 20.2, 'L') == '3G1-20L'
    assert girder_side_location('3G1', 18.9, 20.2, 'L') == '3G1-18.9L~20.2L'
    # 右側視圖 x 自 A2 端量起，位置仍由 A1 端起算
    assert _side(view='side_right', x=14, width=2).location_code(20.0) == '3G1-4R~6R'


def test_side_defects_join_plan_callout():
    pm = _plan()
    a = _bottoms(pm)
    notes = side_notes_for_plan([*a, _side()], 3, pm)
    txt = format_group_callout([*a, *notes], 9.0)
    assert '維修位置:3G1-4~6、9~11、20L' in txt and '0.6m*0.18m' in txt
    # 只寫 20L 的自訂位置補上主梁編號
    assert side_notes_for_plan([_side(x=18.9, width=1.3, location_text='20L')], 3, pm)[0].location_code() == '3G1-20L'
    # 與平面圖彎折同一處者不重複計；護欄等平面圖看不到者留在側視圖
    assert side_notes_for_plan([*a, _side(x=4.0, width=2.0)], 3, pm) == []
    assert side_notes_for_plan([_side(component_code='')], 3, pm) == []


def test_new_box_appears_on_active_side_view(sd):
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE, TAB_SIDE
    sd.set_annotations(_bottoms(sd._plan_model))
    sd.show_tab(TAB_GIRDER_SIDE)
    sd.girder_only_box.setCurrentIndex(sd.girder_only_box.findData('3G1'))
    QApplication.processEvents()
    a = sd.add_rebar_annotation()
    c = sd.girder_left_canvas
    assert (a.view, a.component_code, a.output_group, a.y, a.height) == ('side_left', '3G1', '3G1', 0.0, 0.18)
    assert a in c.overlay.visible_items() and c.overlay.is_enabled()
    r = c.overlay.transform().rect_to_px(a.x, a.y, a.width, a.height)
    assert c.rect().contains(r.toRect())
    assert all(a.x >= s[1] + s[3] or a.x + a.width <= s[1] for s in c._wrap_strips)       # 不壓在既有彎折上
    # 點右側視圖後，新增在右側
    QTest.mouseClick(sd.girder_right_canvas, Qt.LeftButton, pos=sd.girder_right_canvas.rect().center())
    assert sd.add_rebar_annotation().view == 'side_right'
    # 橋跨側視圖左右並覽同樣依最後點按的一側
    sd.show_tab(TAB_SIDE)
    sd.side_view_box.setCurrentIndex(sd.side_view_box.findData('both'))
    QApplication.processEvents()
    b = sd.add_rebar_annotation()
    assert b.view == 'side_right' and b in sd.side_canvas_right.overlay.visible_items()


def test_copy_bend_is_independent(sd):
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE
    sd.set_annotations(_bottoms(sd._plan_model))
    sd.show_tab(TAB_GIRDER_SIDE)
    sd.girder_only_box.setCurrentIndex(sd.girder_only_box.findData('3G1'))
    QApplication.processEvents()
    assert [s[6] for s in sd.girder_left_canvas._wrap_strips] == ['No.2 3G1-4L~6L', 'No.2 3G1-9L~11L']
    c = sd.copy_bend_to_side('A2')
    assert (c.view, c.target_no, c.width, c.height, c.x) == ('side_left', 'No.2', 2.0, 0.18, 11.5)
    src = next(a for a in sd._annotations if a.id == 'A2')
    src.wrap_left_m = 0.5
    src.y = 1.0
    assert (c.x, c.height) == (11.5, 0.18)
    assert sd.copy_bend_to_side('A2', 'side_right') is None        # 該側沒有彎折


def test_pick_component_on_side_view(sd):
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE, TAB_SIDE
    sd.set_annotations([])
    sd.show_tab(TAB_GIRDER_SIDE)
    sd.girder_only_box.setCurrentIndex(sd.girder_only_box.findData('3G2'))
    QApplication.processEvents()
    sd.start_component_pick()
    c = sd.girder_right_canvas
    QTest.mouseClick(c, Qt.LeftButton, pos=c.overlay.transform().to_px(10, 0.8).toPoint())
    a = sd._annotations[-1]
    assert (a.view, a.component_code, a.y, a.height) == ('side_right', '3G2', 0.0, 1.7) and a.shape_valid
    assert not any(k.overlay.is_pick_mode() for k in sd._side_canvases())
    sd.show_tab(TAB_SIDE)
    QApplication.processEvents()
    sd.start_component_pick()
    c = sd.side_canvas
    QTest.mouseClick(c, Qt.LeftButton, pos=c.overlay.transform().to_px(10, 2.3).toPoint())
    assert sd._annotations[-1].component_code == 'S3-L護欄' and sd._annotations[-1].location_text == ''


def test_dxf_side_tags_and_single_plan_callout(tmp_path):
    anns = [*_bottoms(_plan()), _side(output_group='3G1')]
    layout = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    for b in layout.blocks:
        b.visible = False
    layout.blocks += [sl.LayoutBlock(id='pl', kind=sl.BLOCK_PLAN_LOWER, label='S3', x=4, y=8, ref=3),
                      sl.LayoutBlock(id='sd', kind=sl.BLOCK_SIDE_LEFT, label='3G1', x=30, y=8, ref=3, group='3G1')]
    doc, _ = cad_export.build_preview_dxf_doc(None, '測試橋', BRIDGE, scale=100, annotations=anns, layout_plan=layout)
    msp = doc.modelspace()
    texts = [e.dxf.text for e in msp.query('TEXT')]
    assert {'No.2 3G1-4L~6L', 'No.2 3G1-9L~11L', 'No.2 3G1-20L'} <= set(texts)
    callouts = [e.plain_text().replace('\n', '') for e in msp.query('MTEXT') if 'No.2' in e.plain_text()]
    assert len(callouts) == 1 and '3G1-4~6、9~11、20L' in callouts[0]
    doc.saveas(tmp_path / 'o.dxf')


def test_drawing_only_fields_are_not_saved(tmp_path):
    f = tmp_path / '橋'
    f.mkdir()
    save_annotations(f, [_side()])
    assert load_annotations(f)[0].from_side is False


def _dialog(anns, i=0):
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    QApplication.instance() or QApplication([])
    return AnnotationNoteDialog(anns[i], siblings=anns, ref_width_m=9.0, plan_model=_plan())


def test_note_dialog_fills_merged_texts():
    anns = [*_bottoms(_plan()), _side()]
    dlg = _dialog(anns)
    assert dlg.loc_edit.text() == '3G1-4~6、9~11、20L' and dlg.det_edit.text() and dlg.meth_edit.text()
    assert '維修位置:3G1-4~6、9~11、20L' in dlg.preview.toPlainText()
    # 沒改就按確定：仍為自動文字，不寫死
    r = dlg.result_annotation()
    assert (r.location_text, r.deterioration, r.method) == ('', '', '')
    # 改編號：預設整組一起改，文字不變；取消同步則只改這一筆，未改過的欄位跟著更新
    dlg.no_edit.setText('No.9')
    assert dlg.loc_edit.text() == '3G1-4~6、9~11、20L' and dlg.preview.toPlainText().startswith('No.9')
    dlg.sync_group_cb.setChecked(False)
    assert dlg.loc_edit.text() == '3G1-4~6'


def test_line_breaks_kept_until_position_changes(tmp_path):
    anns = [*_bottoms(_plan()), _side()]
    dlg = _dialog(anns)
    dlg.loc_edit.setText('3G1-4~6、\n9~11、20L')
    dlg.det_edit.setText('混凝土剝落\n鋼筋外露')
    anns[0] = dlg.result_annotation()
    f = tmp_path / '橋'
    f.mkdir()
    save_annotations(f, anns)
    anns = load_annotations(f)

    def text():
        return format_group_callout([*anns[:2], *side_notes_for_plan(anns, 3, _plan())], 9.0)
    assert '維修位置:3G1-4~6、\n9~11、20L\n劣化類型:混凝土剝落\n鋼筋外露' in text()
    assert _dialog(anns).loc_edit.text() == '3G1-4~6、\n9~11、20L'
    anns[1].y = 12.0
    assert '維修位置:3G1-4~6、12~14、20L\n' in text()
    assert _dialog(anns).loc_edit.text() == '3G1-4~6、12~14、20L'
    # 真正改過文字者維持使用者的內容，並補上還沒寫到的側面位置
    dlg = _dialog(anns)
    dlg.loc_edit.setText('3G1底面')
    anns[0] = dlg.result_annotation()
    assert '維修位置:3G1底面、3G1-20L\n' in text()


def test_sync_does_not_overwrite_side_positions(sd, monkeypatch):
    from bridgerepair.ui import annotation_actions as aa
    sd.set_annotations([_side('S1', x=2.0, width=2.0), _side('S2', x=8.0, width=2.0)])

    def fake_exec(dlg):
        assert dlg.loc_edit.text() == '3G1-2L~4L、8L~10L'      # v6.90.001 起為整則引線的位置
        dlg.loc_edit.setText('3G1左側面')
        return True
    monkeypatch.setattr(aa.AnnotationNoteDialog, 'exec', fake_exec)
    sd.open_note_dialog('S1')
    assert [a.location_text for a in sd._annotations] == ['', '']
    assert [a.callout_loc['text'] for a in sd._annotations] == ['3G1左側面'] * 2


def test_side_views_face_the_bridge(sd):
    """左側視圖 A2 在左、A1 在右；右側視圖相反（畫布與 DXF）。"""
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE
    anns = _bottoms(sd._plan_model)
    for a in anns:
        a.wrap_right_m = 0.18
    sd.set_annotations(anns)
    sd.show_tab(TAB_GIRDER_SIDE)
    sd.girder_only_box.setCurrentIndex(sd.girder_only_box.findData('3G1'))
    QApplication.processEvents()
    layout = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    for b in layout.blocks:
        b.visible = False
    layout.blocks += [sl.LayoutBlock(id=k, kind=k, label=k, x=20, y=y, ref=3, group='3G1')
                      for k, y in ((sl.BLOCK_SIDE_LEFT, 30), (sl.BLOCK_SIDE_RIGHT, 12))]
    doc, _ = cad_export.build_preview_dxf_doc(None, '測試橋', BRIDGE, scale=100, annotations=anns, layout_plan=layout)
    dxf_x = {e.dxf.text: e.dxf.align_point.x for e in doc.modelspace().query('TEXT') if e.dxf.text.startswith('No.2')}
    for c, suf, near_a1_is_right in ((sd.girder_left_canvas, 'L', True), (sd.girder_right_canvas, 'R', False)):
        px = {s[6]: c.overlay.transform().rect_to_px(*s[1:5]).center().x() for s in c._wrap_strips}
        for pos in (px, dxf_x):
            assert (pos[f'No.2 3G1-4{suf}~6{suf}'] > pos[f'No.2 3G1-9{suf}~11{suf}']) is near_a1_is_right


def _renumber_setup(sd):
    anns = _bottoms(sd._plan_model)
    other = DefectAnnotation(id='B1', view='plan', span_index=3, x=5.0, y=2.0, width=0.5, height=0.5, target_no='No.3')
    far = DefectAnnotation(id='C1', view='plan', span_index=1, x=5.0, y=2.0, width=0.5, height=0.5, target_no='No.2')
    sd.set_annotations([*anns, _side(), other, far])
    return lambda: {a.id: a.target_no for a in sd.annotations()}


def test_changing_no_applies_to_whole_group(sd, monkeypatch):
    nos = _renumber_setup(sd)
    sd._selected_ann_id, sd._selected_ann_ids = 'A1', ['A1']
    sd._refresh_ann_inspector()
    # 打字途中不改（No.3x 不會先併進 No.3），按 Enter 才整組改；側視圖同組一起改，別跨不動
    sd.ann_no_edit.setText('No.3')
    assert nos()['A1'] == 'No.2'
    sd.ann_no_edit.setText('No.31')
    sd.ann_no_edit.editingFinished.emit()
    assert nos() == {'A1': 'No.31', 'A2': 'No.31', 'S1': 'No.31', 'B1': 'No.3', 'C1': 'No.2'}
    sd.undo_annotations()
    assert nos() == {'A1': 'No.2', 'A2': 'No.2', 'S1': 'No.2', 'B1': 'No.3', 'C1': 'No.2'}


@pytest.mark.parametrize('how, moved, other', [('swap', 'No.3', 'No.2'), ('merge', 'No.3', 'No.3'), ('', 'No.2', 'No.3')])
def test_changing_no_to_used_number_asks(sd, monkeypatch, how, moved, other):
    nos = _renumber_setup(sd)
    asked = []
    monkeypatch.setattr(sd, '_ask_number_conflict', lambda *a: asked.append(a) or how)
    sd._selected_ann_id, sd._selected_ann_ids = 'A2', ['A1', 'A2']                      # 多選整組
    sd._refresh_ann_inspector()
    assert not sd.ann_multi_wrap.isHidden() and sd.ann_multi_no_edit.text() == 'No.2'
    sd.ann_multi_no_edit.setText('No.3')
    sd.ann_multi_no_edit.editingFinished.emit()
    assert asked == [('No.3', 1, 'No.2')]
    assert nos() == {'A1': moved, 'A2': moved, 'S1': moved, 'B1': other, 'C1': 'No.2'}


def test_note_dialog_changes_group_number(sd, monkeypatch):
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    nos = _renumber_setup(sd)
    sync = [True]

    def run(dlg):
        dlg.no_edit.setText('No.7')
        dlg.sync_group_cb.setChecked(sync[0])
        return 1
    monkeypatch.setattr(AnnotationNoteDialog, 'exec', run)
    sd.open_note_dialog('A1')
    assert [nos()[k] for k in ('A1', 'A2', 'S1', 'C1')] == ['No.7', 'No.7', 'No.7', 'No.2']
    sd.undo_annotations()
    sync[0] = False
    sd.open_note_dialog('A1')
    assert [nos()[k] for k in ('A1', 'A2', 'S1')] == ['No.7', 'No.2', 'No.2']


def test_renumber_keeps_other_numbers_in_shared_leader(sd):
    """合併引線但保留各自編號：只改同編號者。"""
    a, b = _bottoms(sd._plan_model)
    c = DefectAnnotation(id='B1', view='plan', span_index=3, x=5.0, y=2.0, width=0.5, height=0.5, target_no='No.3', leader_group='G1')
    a.leader_group = b.leader_group = 'G1'
    sd.set_annotations([a, b, c])
    sd._selected_ann_id, sd._selected_ann_ids = 'A1', ['A1']
    sd._refresh_ann_inspector()
    sd.ann_no_edit.setText('No.8')
    sd.ann_no_edit.editingFinished.emit()
    assert [x.target_no for x in sd.annotations()] == ['No.8', 'No.8', 'No.3']
