"""v5.70：平面圖直式／橫式的引線說明各存一組位置、切換鈕顏色、橫式自動排開、排版自動帶入方向。"""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from . import test_v480 as t
from .test_v480 import BRIDGE, sd  # noqa: F401

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.leader_layout import leader_pos, local_dims_pos, stack_callouts


def _anns(**kw):
    gs = t._plan().girders
    return [DefectAnnotation(id=i, view='plan', span_index=3, x=gs[g].x_left, y=y, width=round(gs[g].width, 2), height=1.5,
                             target_no=f'No.{n}', component_code=gs[g].code, **kw)
            for i, g, y, n in (('a', 0, 2, 1), ('b', 1, 5, 2), ('c', 2, 9, 3), ('d', 3, 13, 4), ('e', 0, 17, 5))]


def _open(w, anns, state=None):
    w.set_annotations(anns, diagram_state=state)
    w.span_box.setCurrentIndex(w.span_box.findData(3))
    w.set_annotate_mode(True)
    QApplication.processEvents()
    w.plan_canvas.grab()


def _drag(w, key, dx, dy):
    ov, c = w.plan_canvas.overlay, w.plan_canvas
    p = next(r for r, g in ov._callout_rects if g[0].id == key).center().toPoint()
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=p)
    for f in (0.5, 1.0):
        QTest.mouseMove(c, p + QPointF(dx * f, dy * f).toPoint())
        c.grab()
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=p + QPointF(dx, dy).toPoint())
    c.grab()


def _color(w):
    return next(n for n, c in (('gray', '#eef1f5'), ('red', '#fde0e0'), ('yellow', '#fff3c4'), ('green', '#cfeed8'))
                if c in w.plan_dir_btn.styleSheet())


def test_two_directions_keep_separate_positions_and_button_color(sd):  # noqa: F811
    _open(sd, [])
    assert _color(sd) == 'gray'
    anns = _anns()
    _open(sd, anns)
    assert _color(sd) == 'red' and sd.plan_dir_btn.text().startswith('⇄ 直式')
    _drag(sd, 'a', 25, -30)
    vert = (anns[0].leader_side, anns[0].leader_dx, anns[0].leader_dy)
    assert vert != ('', 0.0, 0.0) and not anns[0].leader_h and _color(sd) == 'red'      # 還有四則沒排
    sd.plan_dir_done_chk.click()
    assert _color(sd) == 'yellow' and '直✓ 橫✗' in sd.plan_dir_btn.text()

    sd.plan_dir_btn.click()
    sd.plan_canvas.grab()
    assert sd.plan_canvas.rotation() == 90 and not sd.plan_dir_done_chk.isChecked()
    before = {g[0].id: r.topLeft() for r, g in sd.plan_canvas.overlay._callout_rects}
    _drag(sd, 'c', 40, -30)
    after = {g[0].id: r.topLeft() for r, g in sd.plan_canvas.overlay._callout_rects}
    moved = after['c'] - before['c']
    assert abs(moved.x() - 40) < 4 and abs(moved.y() + 30) < 4
    assert all((after[i] - before[i]).manhattanLength() < 4 for i in 'abde')           # 其他說明不跟著跳
    assert (anns[0].leader_side, anns[0].leader_dx, anns[0].leader_dy) == vert         # 直式不受影響
    sd.plan_dir_done_chk.click()
    assert _color(sd) == 'green'
    # 新增一則後兩個方向都有未排的
    sd._annotations.append(DefectAnnotation(id='n', view='plan', span_index=3, x=1, y=1, target_no='No.9'))
    sd._sync_overlays()
    assert _color(sd) == 'red'
    # 存檔再讀回
    back = DefectAnnotation.from_dict(anns[2].to_cad_dict())
    assert back.leader_h == anns[2].leader_h and back.leader_ok == anns[2].leader_ok


def test_drag_below_deck_switches_to_bottom(sd):  # noqa: F811
    anns = _anns()
    _open(sd, anns)
    sd.plan_dir_btn.click()
    sd.plan_canvas.grab()
    r0 = next(r for r, g in sd.plan_canvas.overlay._callout_rects if g[0].id == 'c')
    _drag(sd, 'c', 0, sd.plan_canvas.height() - 60 - r0.center().y())
    r1 = next(r for r, g in sd.plan_canvas.overlay._callout_rects if g[0].id == 'c')
    assert leader_pos(anns[2], True)[0] == 'bottom' and abs(r1.center().y() - (sd.plan_canvas.height() - 60)) < 40


def test_old_annotations_go_to_current_direction(sd):  # noqa: F811
    def old(side, dx):
        d = _anns(leader_side=side, leader_dx=dx)[0].to_cad_dict()
        d.pop('leader_h'), d.pop('leader_ok')
        return DefectAnnotation.from_dict(d)
    a = old('left', 2.0)
    _open(sd, [a], {'plan_rotations': {'lower@3': 90}})
    assert a.leader_h['side'] == 'left' and a.leader_h['dx'] == 2.0 and (a.leader_side, a.leader_dx) == ('', 0.0) and a.leader_ok == ['h']
    b = old('left', 2.0)
    _open(sd, [b], {})
    assert not b.leader_h and b.leader_dx == 2.0 and b.leader_ok == ['v']


def test_note_dialog_edits_current_direction(sd):  # noqa: F811
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    a = _anns(leader_side='left', leader_dx=1.0)[0]
    dlg = AnnotationNoteDialog(a, horiz=True)
    assert dlg.leader_side_box.currentData() == '' and dlg.result_annotation().leader_h == {}
    dlg.leader_side_box.setCurrentIndex(dlg.leader_side_box.findData('bottom'))
    dlg.dim_h_box.setCurrentIndex(1)
    out = dlg.result_annotation()
    assert (out.leader_side, out.leader_dx, out.dim_h_pos) == ('left', 1.0, 'below')
    assert out.leader_h['side'] == 'bottom' and out.leader_h['dim_h'] == 'above' and out.leader_ok == ['h']
    assert local_dims_pos(out, 90) == (True, True) and local_dims_pos(out, 270) == (False, False) and local_dims_pos(out, 0) == (False, False)


def _dxf(anns, rot):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='S3', x=10, y=14, width=25.6, height=25.8, ref=3, rotation=rot)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    return {e.plain_text().split('\n')[0]: e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.')}


@pytest.mark.parametrize('rot', (90, 270))
def test_dxf_horizontal_ignores_vertical_offsets_and_never_overlaps(rot):
    base = _dxf(_anns(), rot)
    messy = _dxf(_anns(leader_side='left', leader_dx=9.0, leader_dy=-8.0), rot)
    pos = lambda d: {k: (round(e.dxf.insert.x, 2), round(e.dxf.insert.y, 2)) for k, e in d.items()}
    assert len(base) == 5 and pos(base) == pos(messy)                                  # 直式的偏移不影響橫式
    boxes = [(e.dxf.insert.x, e.dxf.insert.y, e.dxf.insert.x + 9.0, e.dxf.insert.y - 2.6) for e in base.values()]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] >= b[1] or b[3] >= a[1]
    fixed = _anns()
    fixed[4].leader_h = {'side': 'top', 'dx': 3.0, 'dy': 20.0}
    assert abs(_dxf(fixed, rot)['No.5'].dxf.insert.y - base['No.5'].dxf.insert.y) > 1.0  # 橫式設定有套用
    assert pos(_dxf(fixed, 0)) == pos(_dxf(_anns(), 0))                                # 不影響直式


def test_stack_avoids_text_and_is_fast():
    items = [(str(i), [2.0 * i, 2.0 * i + (5 if i % 4 == 0 else 0)], 9.0, 3.0) for i in range(12)]
    t0 = time.perf_counter()
    pos = stack_callouts(items, -5, 40, 0.4)
    assert time.perf_counter() - t0 < 0.5
    bs = [(x, y, x + 9.0, y + 3.0) for x, y in pos.values()]
    assert all(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1] for i, a in enumerate(bs) for b in bs[i + 1:])


def test_layout_inserts_plan_in_drawn_direction(sd):  # noqa: F811
    sd.set_sheet_layout_context(bridge_name='橋', full_width_m=9.0, span_length_m=20.0, span_count=3)
    _open(sd, _anns())
    sd.plan_dir_btn.click()
    c = sd.layout_composer
    item = lambda key: next(i for i in range(c.drawing_list.count()) if c.drawing_list.item(i).data(Qt.ItemDataRole.UserRole) == key)
    key3, key1 = sl.block_id_for(sl.BLOCK_PLAN_LOWER, 3), sl.block_id_for(sl.BLOCK_PLAN_LOWER, 1)
    for k in (key3, key1):
        c._on_drawing_item_clicked(c.drawing_list.item(item(k)))
    rot = {b.ref_no: b.rotation for b in c.plan().blocks_of(sl.BLOCK_PLAN_LOWER) if b.visible}
    assert rot == {3: 90, 1: 0}
