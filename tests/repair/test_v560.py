"""v5.60：出圖排版預設只放位置圖，其他圖面自行勾選。"""
from __future__ import annotations

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog

CTX = dict(bridge_name='橋', full_width_m=9.0, span_length_m=20.0, span_count=3)
PHOTOS = [{'filename': f'{i}.jpg', 'caption': f'照片{i}'} for i in range(9)]


def _composer(**kw):
    QApplication.instance() or QApplication([])
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    c = SheetLayoutComposer()
    c.set_bridge_context(**CTX, **kw)
    return c


def _visible(plan):
    return [b.kind for b in plan.blocks if b.visible]


def _tick(c, key):
    it = next(c.drawing_list.item(i) for i in range(c.drawing_list.count())
              if c.drawing_list.item(i).data(Qt.ItemDataRole.UserRole) == key)
    c._on_drawing_item_clicked(it)


def test_only_location_by_default_then_user_ticks():
    c = _composer(photos=PHOTOS, annotation_count=2)
    assert _visible(c.plan()) == [sl.BLOCK_LOCATION] and c.plan().page_count == 1
    photos = [i.key for i in c._catalog() if i.kind == sl.BLOCK_PHOTO]
    for key in ('plan_lower', *photos[:3]):
        _tick(c, key)
    assert sorted(_visible(c.plan())) == sorted([sl.BLOCK_LOCATION, sl.BLOCK_PLAN_LOWER] + [sl.BLOCK_PHOTO] * 3)
    assert not [s for s in c.plan().check_issues() if '重疊' in s]
    # 換比例保留勾選；恢復預設回到只有位置圖
    before = sorted(_visible(c.plan()))
    c.scale_box.setCurrentIndex(c.scale_box.findData(200))
    assert c.plan().scale == 200 and sorted(_visible(c.plan())) == before and sl.BLOCK_NOTES not in before
    c.reflow_btn.click()
    assert _visible(c.plan()) == [sl.BLOCK_LOCATION] and c.plan().page_count == 1


def test_scale_change_before_ticking_resizes_location():
    c = _composer()
    w = c.plan().block_of(sl.BLOCK_LOCATION).width
    c.plan().section_show_railing = False
    exported = c.plan_at_scale(200)                      # 匯出時改選比例：仍只有位置圖，原排版不動
    assert _visible(exported) == [sl.BLOCK_LOCATION] and abs(exported.block_of(sl.BLOCK_LOCATION).width - 2 * w) < 0.02
    assert exported.section_show_railing is False
    assert c.plan().scale == 100 and c.plan().block_of(sl.BLOCK_LOCATION).width == w


def test_saved_layout_kept_and_new_photos_not_inserted():
    saved = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=20.0, span_count=3, photos=PHOTOS[:2])
    saved = sl.SheetLayoutPlan.from_dict(saved.to_dict())
    before = _visible(saved)
    c = _composer(photos=PHOTOS[:2], saved_plan=saved)
    assert _visible(c.plan()) == before
    c.sync_photos(PHOTOS[:3])
    assert _visible(c.plan()).count(sl.BLOCK_PHOTO) == 2
    c.sync_photos([{'filename': '改名.jpg', 'caption': '改名'}] + PHOTOS[1:3])     # 更名的照片仍留在原位
    assert _visible(c.plan()).count(sl.BLOCK_PHOTO) == 2
