"""v8.30：局部斷面圖頁可直接拖曳文字，位置與出圖排版共用。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.cad.view_details import local_detail_block_mag
from bridgerepair.core.local_detail import KEY_COMBO, KEY_DIA_END, KEY_GIRDER, KEY_SLAB, available_details, build_local_detail

from .test_v460 import T_BRIDGE, widget  # noqa: F401


def _show(sd, *keys):
    for k in keys:
        sd._local_detail_chks[k].setChecked(True)
    cv = sd.local_detail_canvas
    cv.setParent(None)
    cv.resize(1200, 700)
    cv.show()
    cv.grab()
    return cv


def _box(cv, key, text):
    cv.grab()
    return next(t for t in cv._texts if t[:2] == (key, text))


def _drag(cv, key, text, dx, dy):
    c = _box(cv, key, text)[2].center().toPoint()
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=c)
    cv._drag_to(QPointF(c + QPoint(dx, dy)))
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=c + QPoint(dx, dy))


def _sheet(sd, key):
    """出圖上各文字的位置。"""
    plan = sd.layout_composer.plan()
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', T_BRIDGE, scale=100, annotations=[], layout_plan=plan)
    return {e['key']: e for e in cad_export.page_elements(doc, active, plan.detail_block(key).id)}


@pytest.mark.parametrize('cs', [1.0, 1.5])
@pytest.mark.parametrize('key,text', [(KEY_GIRDER, 'l:主梁#0'), (KEY_GIRDER, 'dv:H#0'), (KEY_GIRDER, 'dh:#0'), (KEY_DIA_END, 'l:端隔梁#0'), (KEY_SLAB, 'l:橋面板#0'), (KEY_COMBO, 'dv:h#0')])
def test_drag_moves_text_on_sheet_by_the_same_section_length(widget, key, text, cs):  # noqa: F811
    sd = widget
    cv = _show(sd, key)
    blk = sd.layout_composer.plan().detail_block(key)
    blk.custom_scale = cs
    sd._refresh_local_details()
    a, before = _box(cv, key, text), _sheet(sd, key)
    _drag(cv, key, text, 40, -25)
    b, after = _box(cv, key, text), _sheet(sd, key)
    moved = b[2].center() - a[2].center()
    assert (moved.x(), moved.y()) == pytest.approx((40, -25), abs=1.0)
    mag = local_detail_block_mag(next(d for d in cv.drawings() if d.key == key), blk, 1.0)
    want = moved.x() / a[3] * mag, -moved.y() / a[3] * mag
    assert [after[text]['rect'][i] - before[text]['rect'][i] for i in (0, 1)] == pytest.approx(want, abs=0.02)
    for k in before:                                # 其他文字不動
        if k not in (text, 'graphic'):
            assert after[k]['rect'] == pytest.approx(before[k]['rect'], abs=1e-6)


def test_layout_page_and_undo_update_the_tab(widget):  # noqa: F811
    sd, lc = widget, widget.layout_composer
    cv = _show(sd, KEY_GIRDER)
    home = _box(cv, KEY_GIRDER, 'l:主梁#0')[2].center()
    _drag(cv, KEY_GIRDER, 'l:主梁#0', 30, 20)
    lc.undo()
    assert _box(cv, KEY_GIRDER, 'l:主梁#0')[2].center() == home
    blk = lc.plan().detail_block(KEY_GIRDER)
    blk.set_tweak('l:主梁#0', dx=1.0)               # 排版頁「微調內容」移動
    lc._tweak_changed(blk)
    assert _box(cv, KEY_GIRDER, 'l:主梁#0')[2].center().x() > home.x() + 5
    cv.text_reset_requested.emit(KEY_GIRDER, '')
    assert _box(cv, KEY_GIRDER, 'l:主梁#0')[2].center() == home and not lc.plan().detail_block(KEY_GIRDER).tweaks


def test_position_kept_when_value_or_name_changes(widget):  # noqa: F811
    sd = widget
    cv = _show(sd, KEY_GIRDER)
    _drag(cv, KEY_GIRDER, 'dv:H#0', -10, 15)
    _drag(cv, KEY_GIRDER, 'l:主梁#0', 20, 10)
    plan = sd.layout_composer.plan()
    want = {k: dict(v) for k, v in plan.detail_block(KEY_GIRDER).tweaks.items()}
    assert set(want) == {'dv:H#0', 'l:主梁#0'}
    sd._local_bend_spins[KEY_GIRDER].setValue(35)
    plan.set_detail_text(KEY_GIRDER, {'labels': {'主梁': 'G1主梁'}})
    sd._refresh_local_details()
    got = _sheet(sd, KEY_GIRDER)
    assert got['dv:H#0']['text'] == 'H=35' and got['l:主梁#0']['text'] == 'G1主梁'
    assert plan.detail_block(KEY_GIRDER).tweaks == want and set(cv._offsets[KEY_GIRDER]) == set(want)
    again = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    assert again.detail_block(KEY_GIRDER).tweaks == want


def test_positions_saved_by_older_versions_are_kept(widget):  # noqa: F811
    sd = widget
    _show(sd, KEY_GIRDER, KEY_DIA_END)
    plan = sd.layout_composer.plan()
    home = _sheet(sd, KEY_GIRDER)
    plan.detail_block(KEY_GIRDER).tweaks = {'t:主梁#0': {'dx': 0.5}, 't:H=25#0': {'dy': 0.4}}
    plan.detail_block(KEY_DIA_END).tweaks = {'t:端#0': {'dx': 0.3}}
    got = _sheet(sd, KEY_GIRDER)
    assert got['l:主梁#0']['rect'][0] - home['l:主梁#0']['rect'][0] == pytest.approx(0.5, abs=0.01)
    assert plan.detail_block(KEY_GIRDER).tweaks == {'l:主梁#0': {'dx': 0.5}, 'dv:H#0': {'dy': 0.4}}
    assert plan.detail_block(KEY_DIA_END).tweaks == {'l:端隔梁#0': {'dx': 0.3}}


def test_click_and_double_click_do_not_move(widget):  # noqa: F811
    sd = widget
    cv = _show(sd, KEY_GIRDER)
    got = []
    cv.text_edit_requested.disconnect()
    cv.text_edit_requested.connect(got.append)
    c = _box(cv, KEY_GIRDER, 'l:主梁#0')[2].center().toPoint()
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=c)
    QTest.mouseDClick(cv, Qt.MouseButton.LeftButton, pos=c)
    assert got == [KEY_GIRDER] and not sd.layout_composer.plan().detail_block(KEY_GIRDER).tweaks


def test_combo_follows_girder_and_slab_settings(widget):  # noqa: F811
    sd = widget
    cv = _show(sd, KEY_COMBO)
    texts = lambda: [x[-1] for x in cv.drawings()[0].vdims]          # noqa: E731
    assert {'H=25', 'h=15'} <= set(texts()) and 'H平均25cm、h平均15cm' in cv.drawings()[0].note
    sd._local_bend_spins[KEY_GIRDER].setValue(35)
    sd._local_bend_spins[KEY_SLAB].setValue(10)
    assert {'H=35', 'h=10'} <= set(texts())
    got = {e['text'] for e in _sheet(sd, KEY_COMBO).values()}
    assert {'H=35', 'h=10', '主梁', '橋面板', '主梁及橋面板橫斷面修補示意圖'} <= {t.replace('%%U', '') for t in got}
    box = sd._local_pos_boxes[KEY_GIRDER]
    box.setCurrentIndex(box.findData('bottom'))
    sd._on_local_position_picked(KEY_GIRDER)
    assert not any(t.startswith('H=') for t in texts()) and 'H平均' not in cv.drawings()[0].note


def test_combo_only_for_girder_bridges_and_replaces_old_sketch(widget):  # noqa: F811
    from bridgerepair.core.section import compute_section_model
    for t, mat in (('T型梁', '鋼筋混凝土'), ('I型梁', '預力混凝土'), ('I型梁', '鋼'), ('箱型梁', '預力混凝土')):
        sec = compute_section_model({**T_BRIDGE, 'girder_type': t, 'girder_material': mat})
        d = build_local_detail(KEY_COMBO, sec)
        assert KEY_COMBO in available_details(sec) and len(d.hatches) == 2 and d.labels
    for t in ('實心板梁', '箱涵'):
        sec = compute_section_model({**T_BRIDGE, 'girder_type': t, 'girder_count': ''})
        assert KEY_COMBO not in available_details(sec) and build_local_detail(KEY_COMBO, sec) is None
    lc = widget.layout_composer
    kinds = lambda: [i.kind for i in lc._catalog()]                  # noqa: E731
    assert sl.BLOCK_SECTION_DETAIL not in kinds()
    old = next(i for i in layout_catalog.drawing_catalog(1) if i.kind == sl.BLOCK_SECTION_DETAIL)
    layout_catalog.place_drawing(lc.plan(), old, 0)
    assert sl.BLOCK_SECTION_DETAIL in kinds()                        # 已插入的舊圖仍可取消
