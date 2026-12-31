"""v8.20.002：側視圖等圖塊另設比例後，引線文字留在原來的相對位置，拖曳與微調都有作用。"""
from __future__ import annotations

import json

import pytest

from bridgerepair.core import cad_export, dxf_status, folders, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.callouts import callout_offsets, callout_rect_at

from .test_v480 import BRIDGE

KINDS = [(sl.BLOCK_SIDE_LEFT, 'side_left', 1), (sl.BLOCK_SIDE_RIGHT, 'side_right', 1), (sl.BLOCK_SECTION, 'section', 0), (sl.BLOCK_PIER, 'pier', 1)]


def _ann(view, side='', dx=0.0, dy=0.0):
    return DefectAnnotation(id='a', view=view, span_index=1, x=2, y=0.5, width=1, height=0.5, target_no='No.3', deterioration='木本植物生長',
                            method='橋面、橋台、橋面板、護欄附生植物清理', unit='處', leader_side=side, leader_dx=dx, leader_dy=dy)


def _layout(kind, ref, cs, page=0):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.page_count = 2
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='圖', page=page, x=6, y=22, width=36, height=11, ref=ref, custom_scale=cs)]
    return lay


def _rec(lay, ann, page=0):
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[ann], layout_plan=lay)
    return cad_export.page_callouts(active, page)[0], doc, active


@pytest.mark.parametrize('kind,view,ref', KINDS)
@pytest.mark.parametrize('cs', [0.5, 1.333, 2.0])
@pytest.mark.parametrize('page', [0, 1])
@pytest.mark.parametrize('move', [(2.0, 3.0), (-3.0, 1.5), (1.0, -2.0)])
def test_callout_follows_the_mouse_after_scaling(kind, view, ref, cs, page, move):
    lay = _layout(kind, ref, cs, page)
    a, _d, _p = _rec(lay, _ann(view), page)
    side, dx, dy = callout_offsets(a, *move)
    b, _d, _p = _rec(lay, _ann(view, side, dx, dy), page)
    got = tuple(round(v - u, 2) for u, v in zip(a['rect'][:2], b['rect'][:2]))
    assert got == pytest.approx(move, abs=0.02)
    assert callout_rect_at(a, side, dx, dy) == pytest.approx(b['rect'], abs=0.02)


def test_scaling_keeps_distance_between_text_and_drawing():
    """改比例後，文字相對缺失的高度只差圖形本身放大的量，不會被推到圖框另一頭。"""
    tops = {}
    for cs in (0.5, 1.0, 1.333, 2.0):
        r, _d, _p = _rec(_layout(sl.BLOCK_SIDE_LEFT, 1, cs), _ann('side_left', 'right', 1.0, 2.0))
        top_of_defect = r['pts_y'][1] + 0.25 if cs == 1.0 else 22 + 2.8 + (r['pts_y'][1] + 0.25) * cs
        tops[cs] = round(r['rect'][3] - top_of_defect, 2)
    assert max(tops.values()) - min(tops.values()) <= 0.03


def test_scaled_text_stays_inside_the_frame():
    lay = _layout(sl.BLOCK_SIDE_LEFT, 1, 2.0)
    r, _d, active = _rec(lay, _ann('side_left', 'right', 15.0, 12.0))
    x0, y0, x1, y1 = active.draw_rect
    assert r['rect'][2] <= x1 and r['rect'][3] <= y1


def test_tweaks_inside_a_scaled_side_view():
    lay = _layout(sl.BLOCK_SIDE_LEFT, 1, 1.333)
    _r, doc, active = _rec(lay, _ann('side_left'))
    a = {e['key']: e for e in cad_export.page_elements(doc, active, 's')}
    keys = ['title', next(k for k, e in a.items() if e['text'].startswith('板厚'))]
    for k in keys:
        lay.blocks[0].set_tweak(k, dx=0.5, dy=-0.4)
    _r, doc, active = _rec(lay, _ann('side_left'))
    b = {e['key']: e for e in cad_export.page_elements(doc, active, 's')}
    for k in keys:
        assert [b[k]['rect'][i] - a[k]['rect'][i] for i in (0, 1)] == pytest.approx([0.5, -0.4], abs=0.01)


def test_drag_with_mouse_after_changing_scale():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    app = QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    c.resize(1500, 1000)
    c.set_bridge_context(bridge_name='橋', full_width_m=9, span_length_m=20, span_count=3, photos=[], saved_plan=_layout(sl.BLOCK_SIDE_LEFT, 1, 1.0))
    c.set_cad_preview_source(data=None, excel_values=BRIDGE, annotations=[_ann('side_left')])
    c.show()
    app.processEvents()
    c._selected_id = 's'
    c._sync_block_inspector()
    c.block_scale_spin.setValue(1.333)
    c._on_block_scale_edited()
    c.refresh_cad_preview()
    cv, moved = c.canvas, []
    c.leaders_moved.connect(moved.extend)
    rec = cv._callouts[0]
    x0, y0, x1, y1 = rec['rect']
    start = cv._model_to_screen((x0 + x1) / 2, (y0 + y1) / 2, cv._sheet_rect, cv._px_per_m)
    end = start + QPointF(30, -60)
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=start.toPoint())
    assert cv._drag_callout is rec
    cv._move_callout_to(end, True)
    ghost, delta = cv._ghost, cv._drag_delta_m
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=end.toPoint())
    assert delta[1] > 0.5 and ghost[1] - y0 == pytest.approx(delta[1], abs=0.02)
    m = next(m for m in moved if m['done'])
    b, _d, _p = _rec(c.plan(), _ann('side_left', m['side'], m['dx'], m['dy']))
    assert b['rect'][:2] == pytest.approx(ghost[:2], abs=0.02)
    c.deleteLater()
    app.processEvents()


@pytest.mark.parametrize('cs,stale', [(1.0, False), (1.333, True)])
def test_only_rescaled_views_need_export_again(tmp_path, cs, stale):
    f = folders.ensure(tmp_path / '01.甲')
    sl.save_sheet_layout(f, _layout(sl.BLOCK_SIDE_LEFT, 1, cs))
    dxf_status.record_export(f, tmp_path / 'a.dxf', [])
    p = f / folders.BASIC / dxf_status.STATE_FILE
    raw = json.loads(p.read_text(encoding='utf-8'))
    raw['draw_revisions'].pop('zoomed')                     # 8.20.001 以前匯出
    p.write_text(json.dumps(raw), encoding='utf-8')
    assert (dxf_status.check(f) is not None) is stale
