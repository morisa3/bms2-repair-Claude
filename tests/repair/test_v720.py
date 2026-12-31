"""v7.20：排版頁直接拖曳引線文字、復原／重做、匯出前檢查漏畫的缺失、單塊縮放的比例標示。"""
from __future__ import annotations

from dataclasses import replace

import pytest

from .test_v480 import BRIDGE, _side

from bridgerepair.core import cad_export, export_check
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad import _state
from bridgerepair.core.cad.callouts import callout_offsets, callout_rect_at
from bridgerepair.core.leader_layout import set_leader_pos


def _ann(i, view, x, y, no, **kw):
    return DefectAnnotation(id=i, view=view, span_index=1, x=x, y=y, width=1.0, height=0.6, target_no=no, component_code='', **kw)


ANNS = {
    sl.BLOCK_PLAN_LOWER: [_ann('a', 'plan', 2, 5, 'No.1'), _ann('b', 'plan', 5, 6, 'No.2'), _ann('c', 'plan', 4, 14, 'No.3')],
    sl.BLOCK_SECTION: [_ann('a', 'section', 2, 0.5, 'No.1'), _ann('b', 'section', 5, 0.6, 'No.2')],
    sl.BLOCK_PIER: [_ann('a', 'pier', 2, 1, 'No.1'), _ann('b', 'pier', 5, 2, 'No.2')],
    sl.BLOCK_SIDE_LEFT: [_ann('a', 'side_left', 3, 1.5, 'No.1'), _ann('b', 'side_left', 9, 1.5, 'No.2')],
}


def _build(kind, anns, **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='', x=12, y=14, width=36, height=30 if 'plan' in kind else 12, ref=1, **kw),
                  *(sl.LayoutBlock(id=f'h{i}', kind=k, label='', visible=False, ref=1) for i, k in enumerate(ANNS) if k != kind)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    return doc, {r['ids'][0]: dict(r) for r in _state.CALLOUTS_OUT}


CASES = [(sl.BLOCK_PLAN_LOWER, {}), (sl.BLOCK_PLAN_LOWER, {'rotation': 90}), (sl.BLOCK_PLAN_LOWER, {'rotation': 270, 'custom_scale': 0.75}),
         (sl.BLOCK_SECTION, {}), (sl.BLOCK_SECTION, {'custom_scale': 0.667}), (sl.BLOCK_PIER, {}), (sl.BLOCK_SIDE_LEFT, {'custom_scale': 1.333})]


@pytest.mark.parametrize('side', ('', 'left', 'top', 'bottom'))
@pytest.mark.parametrize('kind,kw', CASES)
def test_dragged_text_lands_where_dropped_and_others_stay(kind, kw, side):
    anns = [replace(a) for a in ANNS[kind]]
    horiz = kw.get('rotation') in (90, 270)
    if side:
        set_leader_pos(anns[1], horiz, side, 0.5, 0.5)
    _doc, before = _build(kind, anns, **kw)
    assert set(before) == {a.id for a in anns}
    want = {}
    for a in anns:                          # 與排版頁相同：同一張圖其他說明先固定在原位
        rec = before[a.id]
        s, dx, dy = callout_offsets(rec, *((1.5, 1.0) if a.id == 'b' else (0.0, 0.0)))
        want[a.id] = callout_rect_at(rec, s, dx, dy)
        set_leader_pos(a, horiz, s, dx, dy, pin=True)
    x0, y0, *_ = before['b']['rect']
    assert want['b'][:2] == pytest.approx((x0 + 1.5, y0 + 1.0), abs=0.02)
    _doc, after = _build(kind, anns, **kw)
    for i, r in want.items():
        assert after[i]['rect'] == pytest.approx(r, abs=0.03), i


def test_drag_across_defect_switches_side():
    anns = [replace(a) for a in ANNS[sl.BLOCK_PLAN_LOWER]]
    _doc, recs = _build(sl.BLOCK_PLAN_LOWER, anns, rotation=90)
    rec = recs['b']
    d = rec['rect'][3] - rec['pts_y'][0] + 2.0
    s, dx, dy = callout_offsets(rec, 0.0, -d)
    assert rec['side'] == 'top' and s == 'bottom'
    set_leader_pos(anns[1], True, s, dx, dy, pin=True)
    _doc, recs2 = _build(sl.BLOCK_PLAN_LOWER, anns, rotation=90)
    assert recs2['b']['rect'][3] == pytest.approx(rec['rect'][3] - d, abs=0.05)


def test_pin_saved_and_cleared_on_reset():
    a = replace(ANNS[sl.BLOCK_PLAN_LOWER][0])
    set_leader_pos(a, False, 'right', 1, 2, pin=True)
    b = DefectAnnotation.from_dict(a.to_cad_dict())
    assert b.leader_line == {'v_pin': 1.0}
    set_leader_pos(b, False, 'right', 0, 0)
    assert b.leader_line == {} and 'leader_line' not in b.to_cad_dict()


def _tags(doc):
    spaces = [doc.modelspace(), *(b for b in doc.blocks if not b.name.startswith('*'))]
    return {e.dxf.text for sp in spaces for e in sp if e.dxftype() == 'TEXT' and e.dxf.text.startswith('1:')}


@pytest.mark.parametrize('kind', (sl.BLOCK_SECTION, sl.BLOCK_PIER, sl.BLOCK_SIDE_LEFT, sl.BLOCK_PLAN_LOWER))
def test_scale_tag_follows_block_scale(kind):
    assert '1:150' in _tags(_build(kind, [], custom_scale=0.667)[0])
    assert '1:150' not in _tags(_build(kind, [])[0])


def test_missing_annotations():
    plan, pier, side = _ann('p', 'plan', 2, 5, 'No.1'), _ann('q', 'pier', 2, 1, 'No.2'), _side('s')
    side.span_index, side.component_code = 1, '1G1'
    _build(sl.BLOCK_PLAN_LOWER, [plan, pier, side])
    assert [(a.id, w) for a, w in export_check.missing_annotations([plan, pier, side])] == [('q', export_check.NOT_DRAWN)]
    _build(sl.BLOCK_SIDE_LEFT, [plan, pier, side])
    assert [(a.id, w) for a, w in export_check.missing_annotations([plan, pier, side])] == [
        ('p', export_check.NOT_DRAWN), ('q', export_check.NOT_DRAWN), ('s', export_check.NO_TEXT)]
    assert export_check.missing_drawing_hint(side, export_check.NO_TEXT, 'S1 左側視圖') == 'S1 下構平面圖'


# ------------------------------------------------------------ 畫面操作
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture
def diagram():
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    sd = SectionDiagramWidget()
    c = sd.layout_composer
    sd.set_annotations([replace(a) for a in ANNS[sl.BLOCK_PLAN_LOWER]])
    plan = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=1, scale=100)
    for b in plan.blocks:
        b.visible = b.kind == sl.BLOCK_PLAN_LOWER
        if b.visible:
            b.x, b.y, b.page = 12, 12, 0
    c.set_bridge_context(bridge_name='甲', full_width_m=9, span_length_m=20, span_count=1, saved_plan=plan)
    c.set_cad_preview_source(excel_values={**BRIDGE, 'span_count': 1}, annotations=sd.annotations())
    c.resize(1500, 900)
    c.canvas.resize(1100, 800)
    c.refresh_cad_preview()
    c.canvas.grab()
    yield sd
    sd.deleteLater()
    app.processEvents()


def _drag(canvas, start_m, delta_m):
    def px(x, y):
        return canvas._model_to_screen(x, y, canvas._sheet_rect, canvas._px_per_m).toPoint()
    a, b = px(*start_m), px(start_m[0] + delta_m[0], start_m[1] + delta_m[1])
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(canvas, (a + b) / 2)
    QTest.mouseMove(canvas, b)
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)


def test_drag_text_on_layout_page_and_undo(diagram):
    sd, c = diagram, diagram.layout_composer
    cv = c.canvas
    recs = {r['ids'][0]: r for r in cv._callouts}
    assert set(recs) == {'a', 'b', 'c'}
    r = recs['b']['rect']
    blk = c.plan().block_of(sl.BLOCK_PLAN_LOWER)
    at = (blk.x, blk.y)
    _drag(cv, ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), (3.0, -2.0))
    assert (blk.x, blk.y) == at and cv._ghost is not None            # 移動的是文字，不是圖塊
    c.refresh_cad_preview()
    new = {x['ids'][0]: x['rect'] for x in cv._callouts}
    assert new['b'][0] == pytest.approx(r[0] + 3.0, abs=0.15) and new['b'][3] == pytest.approx(r[3] - 2.0, abs=0.15)
    assert new['a'] == pytest.approx(recs['a']['rect'], abs=0.03) and new['c'] == pytest.approx(recs['c']['rect'], abs=0.03)
    assert cv._ghost is None and c.undo_btn.isEnabled() and sd.ann_undo_btn.isEnabled()

    moved = {a.id: a.leader_dx for a in sd.annotations()}
    blk.x += 5.0
    c._on_canvas_layout_changed()
    c.undo()                                                         # 依操作順序：先復原圖塊，再復原文字
    assert c.plan().block_of(sl.BLOCK_PLAN_LOWER).x == at[0] and {a.id: a.leader_dx for a in sd.annotations()} == moved
    c.undo()
    assert all(not a.leader_dx and not a.leader_line for a in sd.annotations()) and not c.undo_btn.isEnabled()
    c.redo()
    c.redo()
    assert {a.id: a.leader_dx for a in sd.annotations()} == moved and c.plan().block_of(sl.BLOCK_PLAN_LOWER).x == at[0] + 5.0

    c.refresh_cad_preview()
    c._reset_callouts(cv._callouts)
    assert all(not a.leader_dx and not a.leader_line for a in sd.annotations())


def test_undo_covers_block_drag_arrange_and_reset(diagram):
    c = diagram.layout_composer
    blk = c.plan().block_of(sl.BLOCK_PLAN_LOWER)
    start = (blk.x, blk.y)
    _drag(c.canvas, (blk.x + 0.5, blk.y + 0.5), (6.0, 4.0))
    assert (blk.x, blk.y) == pytest.approx((start[0] + 6, start[1] + 4), abs=0.8)
    after = (blk.x, blk.y)
    c.auto_reflow()
    assert not any(b.kind == sl.BLOCK_PLAN_LOWER and b.visible for b in c.plan().blocks)
    QTest.keyClick(c, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    c.undo() if not any(b.kind == sl.BLOCK_PLAN_LOWER and b.visible for b in c.plan().blocks) else None
    b = c.plan().block_of(sl.BLOCK_PLAN_LOWER)
    assert b.visible and (b.x, b.y) == after
    c.undo()                                                         # 整段拖曳只算一步
    b = c.plan().block_of(sl.BLOCK_PLAN_LOWER)
    assert (b.x, b.y) == start and not c.undo_btn.isEnabled()
    c.redo()
    c.set_bridge_context(bridge_name='乙', full_width_m=9, span_length_m=20, span_count=1)
    assert not c.undo_btn.isEnabled() and not c.redo_btn.isEnabled()          # 換橋後不可復原到前一座橋的排版


def test_rearrange_photos_button(diagram):
    c = diagram.layout_composer
    c.rearrange_photos_btn.click()
    c.sync_photos([{'filename': 'a.jpg', 'caption': '甲'}])
    assert not c.undo_btn.isEnabled()


def test_export_check_dialog(diagram):
    from bridgerepair.ui.export_check_dialog import ExportCheckDialog, build_report
    pier = _ann('q', 'section', 2, 0.6, 'No.9')
    lay = diagram.layout_composer.plan()
    anns = [*diagram.annotations(), pier]
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE}, scale=100, annotations=anns, layout_plan=lay)
    rep = build_report(anns, lay, doc, active)
    assert rep.needs_confirm and [a.id for a, _w in rep.missing] == ['q']
    dlg = ExportCheckDialog(rep)
    row = dlg.tree.topLevelItem(0).child(0)
    assert 'No.9' in row.text(0) and row.text(2) == '橫斷面圖' and dlg.back_btn.isDefault()
    assert not build_report(diagram.annotations(), lay, doc, active).missing
