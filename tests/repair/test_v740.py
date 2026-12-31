"""v7.40：依實際圖面檢查跨圖面重疊，圖頁狀態燈號與匯出前檢查。"""
from __future__ import annotations

import pytest

from .test_v480 import BRIDGE
from .test_v720 import _ann, diagram  # noqa: F401

from bridgerepair.core import cad_export, dxf_status, folders
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog

CTX = dict(full_width_m=9, span_length_m=20, span_count=3, girder_height_m=1.2, pier_height_m=4)


def _plan(*pages):
    """每頁一組 (種類, 編號, x, y)。"""
    plan = layout_catalog.build_initial_layout(**CTX)
    plan.blocks = [b for b in plan.blocks if b.kind != sl.BLOCK_LOCATION] + [sl.LayoutBlock(id='location', kind=sl.BLOCK_LOCATION, label='位置圖', visible=False)]
    cat = {(i.kind, i.ref): i for i in reversed(layout_catalog.drawing_catalog(3))}
    for p, items in enumerate(pages):
        for kind, ref, x, y in items:
            b = layout_catalog.place_drawing(plan, cat[kind, ref], p, context=CTX)
            b.x, b.y = x, y
    return plan


def _check(plan, anns=(), **kw):
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=list(anns), layout_plan=plan, **kw)
    return cad_export.check_pages(doc, active)


UP, PIER, SIDE_L, SIDE_R = sl.BLOCK_PLAN_UPPER, sl.BLOCK_PIER, sl.BLOCK_SIDE_LEFT, sl.BLOCK_SIDE_RIGHT


def test_overlap_by_drawn_content_not_block_frame():
    # 外框重疊、實際內容沒有碰到：不算
    plan = _plan([(UP, 1, 3, 20), (PIER, 1, 15, 38)])
    assert any('重疊' in s for s in plan.check_issues())
    assert not _check(plan)[0].overlaps
    # 橋墩文字與線條壓到橋面
    plan = _plan([(UP, 1, 3, 20), (PIER, 1, 7, 38)])
    hit = _check(plan)[0].overlaps[0]
    assert hit['reason'] == '文字重疊' and set(hit['blocks']) == {b.id for b in plan.blocks_on_page(0)}
    x0, y0, x1, y1 = hit['rect']
    assert 3 < x0 < x1 < 20 and 36 < y0 < y1 < 48


def test_leader_text_over_other_drawing_and_scaled_block():
    anns = [_ann('a', 'side_left', 3, 1.5, 'No.1')]
    far, near = _plan([(SIDE_L, 1, 3, 40), (UP, 1, 50, 18)]), _plan([(SIDE_L, 1, 3, 40), (UP, 1, 30, 22)])
    assert not _check(far, anns)[0].overlaps
    hit = _check(near, anns)[0].overlaps[0]
    assert '「No.1」' in hit['text'] or 'No.1' in hit['text']
    next(b for b in near.blocks if b.kind == SIDE_L).custom_scale = 0.5             # 縮成圖塊後離開橋面
    assert not _check(near, anns)[0].overlaps


def test_geometry_only_overlap_and_pages_independent():
    plan = _plan([(UP, 1, 3, 20)], [(UP, 2, 3, 20)])
    assert [c.overlaps for c in _check(plan)] == [[], []]
    plan = _plan([(UP, 1, 3, 20), (UP, 2, 8.3, 17)])
    assert _check(plan)[0].overlaps


def test_digest_tracks_page_content():
    anns = [_ann('a', 'side_left', 3, 1.5, 'No.1')]
    plan = _plan([(SIDE_L, 1, 3, 40)], [(SIDE_R, 1, 3, 40)])
    base = [c.digest for c in _check(plan, anns)]
    assert [c.digest for c in _check(plan, anns, sheet_no=7)] == base               # 圖框欄位不影響
    anns[0].x += 1
    moved = [c.digest for c in _check(plan, anns)]
    assert moved[0] != base[0] and moved[1] == base[1]


def test_exported_pages_only_when_comparable(tmp_path):
    f = folders.ensure(tmp_path / '01.甲')
    opt = {'scale': 100, 'layout_scale': 100, 'include_location': True, 'include_photos': True}
    dxf_status.record_export(f, tmp_path / 'a.dxf', [], opt, ['x', 'y'])
    assert dxf_status.exported_pages(f) == ['x', 'y']
    for bad in ({'scale': 50}, {'include_photos': False}):
        dxf_status.record_export(f, tmp_path / 'a.dxf', [], {**opt, **bad}, ['x'])
        assert dxf_status.exported_pages(f) == []
    assert dxf_status.exported_pages(None) == []


# ------------------------------------------------------------ 畫面
def test_lights_links_and_focus(diagram):  # noqa: F811
    from PySide6.QtCore import Qt

    from bridgerepair.ui import layout_pages as slc
    c = diagram.layout_composer
    plan = c.plan()
    lower = next(b for b in plan.blocks if b.visible)
    assert c.page_state(0) == slc.PAGE_OK and '切邊／重疊' in c.status_lbl.text()
    c.add_page()
    c.refresh_cad_preview()
    assert c.page_state(1) == slc.PAGE_EMPTY
    up = next(b for b in plan.blocks if b.kind == UP)
    up.visible, up.page, up.x, up.y = True, 0, lower.x + 4, lower.y
    c.refresh_cad_preview()
    assert c.page_state(0) == slc.PAGE_BAD and '⚠ 1 項' in c.page_list.item(0).text() and '重疊' in c.page_list.item(0).toolTip()
    assert c._page == 1 and not c.canvas._bad_block_ids()
    c._on_issue_link('0')
    assert c._page == 0 and c.canvas._focus and c._selected_id in (up.id, lower.id)
    c.refresh_cad_preview()
    assert c.canvas._bad_block_ids() == {up.id, lower.id} and c.canvas._focus
    c.canvas.grab()
    # 內容改了、還沒重新檢查：不沿用舊結果
    c._stale = True
    c._refresh_status()
    assert c.page_state(0) == slc.PAGE_WAIT and '重新檢查' in c.status_lbl.text() and not c.canvas._bad_block_ids()
    up.visible = False
    c.refresh_cad_preview()
    assert c.page_state(0) == slc.PAGE_OK
    c._exported = [c._checks[0].digest, 'zz']
    assert c.page_state(0) == slc.PAGE_OK
    c._exported = ['zz']
    assert c.page_state(0) == slc.PAGE_CHANGED
    c.live_cad_chk.setChecked(False)                                                # 沒有實圖：改用預估外框
    up.visible = True
    c._refresh_status()
    assert c.page_state(0) == slc.PAGE_BAD and '預估' in c.page_list.item(0).toolTip()
    assert c.status_lbl.textFormat() == Qt.TextFormat.RichText


def test_export_check_lists_overlap_and_jumps(diagram):  # noqa: F811
    from bridgerepair.ui.export_check_dialog import ExportCheckDialog, build_report
    lay, anns = diagram.layout_composer.plan(), diagram.annotations()
    lower = next(b for b in lay.blocks if b.visible)
    up = next(b for b in lay.blocks if b.kind == UP)
    up.visible, up.page, up.x, up.y = True, 0, lower.x + 4, lower.y
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE}, annotations=anns, layout_plan=lay)
    rep = build_report(anns, lay, doc, active)
    assert rep.needs_confirm and len(rep.overlaps) == 1
    dlg = ExportCheckDialog(rep)
    tops = [dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())]
    top = next(t for t in tops if '互相重疊' in t.text(0))
    assert top.child(0).text(0).startswith('S-1：')
    dlg.tree.itemDoubleClicked.emit(top.child(0), 0)
    assert dlg.jump == rep.overlaps[0] and not dlg.result()
    diagram.show_layout_issue(*dlg.jump)
    assert diagram.layout_composer.canvas._focus
