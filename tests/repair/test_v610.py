"""v6.10：DXF 是否需重新匯出（比對內容，不看檔案時間）。"""
import json
import os

import pytest

from bridgerepair.core import dxf_status as ds
from bridgerepair.core import folders, workspace
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation


@pytest.fixture
def bridge(tmp_path):
    folder = folders.ensure(tmp_path / '01.測試橋')
    _save(folder)
    plan = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=1, scale=100)
    workspace.save_bridge_sheet_layout(folder, plan)
    (folder / folders.BASIC / 'cad.json').write_text(json.dumps({'dimensions': {'length': '20', 'pier_data': ''}}), encoding='utf-8')
    photo = folder / folders.OTHER / '01.橋頭近照.jpg'
    photo.parent.mkdir(parents=True, exist_ok=True)
    photo.write_bytes(b'abc')
    return folder, plan, photo


def _save(folder, x=1.0, state=None, **kw):
    workspace.save_bridge_annotations(folder, [DefectAnnotation(id='a', view='plan', x=x, y=1.0, width=1.0, height=1.0)],
                                      diagram_state=state or {}, **kw)


def _export(folder, images=()):
    ds.record_export(folder, folder / 'x.dxf', list(images))


def test_never_exported_and_view_changes_do_not_warn(bridge):
    folder, plan, _ = bridge
    assert ds.check(folder) is None and ds.check(None) is None
    _export(folder)
    _save(folder, state={'span_selection': 2, 'plan_layer': 'upper'})
    plan.confirmed_pages = [0]
    workspace.save_bridge_sheet_layout(folder, plan)
    (folder / folders.BASIC / 'cad.json').write_text(json.dumps({'dimensions': {'length': '20'}, 'x': 1}), encoding='utf-8')
    assert ds.check(folder) is None


def test_unused_photo_added_on_load_does_not_warn(bridge):
    folder, plan, _ = bridge
    _export(folder)
    sl.sync_photo_blocks(plan, [{'filename': '01.橋頭近照.jpg', 'caption': '橋頭近照'}])
    assert [b.visible for b in plan.blocks if b.kind == sl.BLOCK_PHOTO] == [False]
    workspace.save_bridge_sheet_layout(folder, plan)
    assert ds.check(folder) is None
    next(b for b in plan.blocks if b.kind == sl.BLOCK_PHOTO).visible = True
    workspace.save_bridge_sheet_layout(folder, plan)
    assert '出圖排版' in ds.check(folder).reason


def test_each_drawing_change_warns_with_reason(bridge):
    folder, plan, photo = bridge
    _export(folder, [photo])
    _save(folder, x=2.0)
    assert ds.check(folder).stale and '標註' in ds.check(folder).reason
    _save(folder)
    assert ds.check(folder) is None                        # 改回原樣就不需重新匯出
    _save(folder, state={'flow_plans': {'lower:1': {'dir': 'L2R', 'off': [0, 0]}}})
    assert '標註' in ds.check(folder).reason
    _save(folder)
    plan.blocks[0].x += 1
    workspace.save_bridge_sheet_layout(folder, plan)
    assert '出圖排版' in ds.check(folder).reason
    _export(folder, [photo])
    photo.write_bytes(b'changed')
    assert '照片' in ds.check(folder).reason
    photo.unlink()
    assert '照片' in ds.check(folder).reason


def test_unreachable_photo_folder_is_not_a_change(bridge, tmp_path):
    folder, _, _ = bridge
    state = folder / folders.BASIC / ds.STATE_FILE
    _export(folder)
    raw = json.loads(state.read_text(encoding='utf-8'))
    raw['images'] = {str(tmp_path / '離線磁碟' / 'a.jpg'): 5}
    state.write_text(json.dumps(raw), encoding='utf-8')
    assert ds.check(folder) is None


def test_legacy_export_is_only_marked_unconfirmed(bridge):
    folder, _, _ = bridge
    dxf = folder / folders.BASIC / 'cad_export' / '測試橋_工程圖.dxf'
    dxf.parent.mkdir(parents=True, exist_ok=True)
    dxf.write_text('x')
    assert ds.check(folder) is None
    os.utime(dxf, (1, 1))
    assert ds.check(folder).stale is False
