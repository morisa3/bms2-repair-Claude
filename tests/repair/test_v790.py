"""v7.90：出圖前直接修正入圖照片的格式；整體圖面已插入時，構件圖面不提示未出圖。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PIL import Image

from bridgerepair.core import cad_photos
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.workspace import BridgeData


def _photo(path, size=(2560, 1920), **kw):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', size, (90, 90, 90)).save(path, 'JPEG', **kw)
    return path


def test_fix_only_problem_photos(tmp_path):
    exif = Image.Exif()
    exif[274] = 6
    bad, turned = _photo(tmp_path / 'a.JPG', dpi=(72, 72)), _photo(tmp_path / 'b.jpg', (400, 200), exif=exif)
    good, broken = _photo(tmp_path / 'c.jpg'), tmp_path / 'd.jpg'
    broken.write_bytes(b'not a photo')
    before = good.read_bytes()
    assert cad_photos.fix_before_export([bad, bad, turned, good, broken, tmp_path / 'none.jpg']) == ([bad, turned], [broken])
    assert not cad_photos.inspect_photo(bad)['issues'] and Image.open(bad).size == (2048, 1536)
    assert Image.open(turned).size == (200, 400)
    assert good.read_bytes() == before and broken.read_bytes() == b'not a photo'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['a.JPG', 'b.jpg', 'c.jpg', 'd.jpg']       # 不留備份與暫存檔
    assert cad_photos.fix_before_export([bad, turned]) == ([], [])


def test_export_fixes_only_inserted_other_pics(tmp_path):
    from bridgerepair.ui.cad_export_actions import CadExportActionsMixin
    data = BridgeData(tmp_path)
    used, unused = (_photo(data.other_photos / f, dpi=(72, 72)) for f in ('used.jpg', 'unused.jpg'))
    loc = _photo(data.location_image, dpi=(72, 72))
    plan = sl.SheetLayoutPlan(blocks=[
        sl.LayoutBlock(id='l', kind=sl.BLOCK_LOCATION, label=''), sl.LayoutBlock(id='1', kind=sl.BLOCK_PHOTO, label='', photo_filename='used.jpg'),
        sl.LayoutBlock(id='2', kind=sl.BLOCK_PHOTO, label='', photo_filename='unused.jpg', visible=False)])
    logs = []
    assert CadExportActionsMixin._fix_export_photos(SimpleNamespace(data=data, log=logs.append), plan) == [used]
    assert not cad_photos.inspect_photo(used)['issues'] and len(logs) == 1
    assert cad_photos.inspect_photo(unused)['issues'] and cad_photos.inspect_photo(loc)['issues']


@pytest.mark.parametrize('grouped', (False, True))
def test_whole_plan_covers_part_drawings(grouped):
    from dataclasses import replace

    from bridgerepair.core.drawing_marks import drawing_marks

    from .test_v720 import _ann
    from .test_v740 import CTX
    from .test_v780 import PARTS, _item, _setup
    anns = [replace(_ann('g', 'plan', 2, 5, 'No.1'), span_index=2, component_code='2G1', output_group='主梁' if grouped else ''),
            replace(_ann('s', 'plan', 5, 9, 'No.2'), span_index=2, component_code='2S1-1', output_group='橋面板' if grouped else '')]

    def missing(*groups):
        plan, cat = _setup(anns)
        for g in groups:
            layout_catalog.place_drawing(plan, _item(cat, sl.BLOCK_PLAN_LOWER, 2, g), 0, context=CTX)
        return {a.id for m in drawing_marks(cat, plan, anns, span_count=3, parts=PARTS).values() for a in m.missing}
    assert missing('') == missing('主梁', '橋面板') == set()
    assert missing('主梁') == {'s'} and missing() == {'g', 's'}
