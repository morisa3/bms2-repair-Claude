"""v8.20.001：局部斷面圖頁與出圖排版清單列出相同圖面、勾選互相同步。"""
from __future__ import annotations

from PySide6.QtCore import Qt

from bridgerepair.core.local_detail import KEY_GIRDER, KEY_RAIL, KEY_SLAB

from .test_v460 import widget  # noqa: F401


def _rows(lc):
    """排版清單「局部斷面圖」分類的 {圖名: 是否勾選}。"""
    out = {}
    for i in range(lc.drawing_list.count()):
        it = lc.drawing_list.item(i)
        if str(it.data(Qt.ItemDataRole.UserRole) or '').startswith('local_detail'):
            out[it.text().strip()] = it
    return out


def _same(sd):
    tab = {cb.text(): cb.isChecked() for cb in sd._local_detail_chks.values() if not cb.isHidden() and cb.isEnabled()}
    lst = {t: it.checkState() == Qt.CheckState.Checked for t, it in _rows(sd.layout_composer).items()}
    assert lst == tab
    on = {k for k, cb in sd._local_detail_chks.items() if cb.isChecked()}
    assert on == sd.layout_composer.plan().placed_details() == {d.key for d in sd.local_detail_canvas.drawings()}
    return on


def test_ticks_follow_each_other(widget):  # noqa: F811
    sd, lc = widget, widget.layout_composer
    assert _same(sd) == set()
    sd._local_detail_chks[KEY_SLAB].setChecked(True)                 # 局部斷面圖頁 → 排版
    assert _same(sd) == {KEY_SLAB}
    row = next(it for t, it in _rows(lc).items() if t.startswith('主梁'))
    lc._on_drawing_item_clicked(row)                                 # 排版 → 局部斷面圖頁
    assert _same(sd) == {KEY_SLAB, KEY_GIRDER}
    sd._local_detail_chks[KEY_SLAB].setChecked(False)
    assert _same(sd) == {KEY_GIRDER}
    lc.undo()
    assert _same(sd) == {KEY_SLAB, KEY_GIRDER}
    lc.redo()
    assert _same(sd) == {KEY_GIRDER}


def test_merged_railing_is_not_drawn_twice(widget):  # noqa: F811
    sd = widget
    for k in (KEY_SLAB, KEY_RAIL):
        sd._local_detail_chks[k].setChecked(True)
    sd.local_merge_chk.setChecked(True)
    assert _same(sd) == {KEY_SLAB} and '橋面板及護欄橫斷面修補示意圖' in _rows(sd.layout_composer)
    sd._local_detail_chks[KEY_SLAB].setChecked(False)
    assert sd._local_detail_chks[KEY_RAIL].isEnabled() and _same(sd) == set()


def test_changing_bridge_type_keeps_saved_layout(widget):  # noqa: F811
    """切換橋梁時基本資料先更新：不能因此刪掉排版裡的圖。"""
    from bridgerepair.core.section import compute_section_model

    from .test_v460 import T_BRIDGE
    sd = widget
    sd._local_detail_chks[KEY_GIRDER].setChecked(True)
    sd.set_model(compute_section_model({**T_BRIDGE, 'girder_type': '實心板梁', 'girder_count': ''}))
    assert sd.layout_composer.plan().placed_details() == {KEY_GIRDER} and not sd._local_detail_chks[KEY_GIRDER].isChecked()
    sd.set_model(compute_section_model(T_BRIDGE))
    assert _same(sd) == {KEY_GIRDER}
