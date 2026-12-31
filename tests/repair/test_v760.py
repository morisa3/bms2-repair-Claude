"""v7.60：數量統計表自動換行（v7.70 起只列項次、工法、數量）、排版預覽顯示照片。"""
from __future__ import annotations

import re

import pytest

from .test_v480 import BRIDGE
from .test_v720 import _ann
from .test_v740 import _plan

from bridgerepair.core import cad_export, dxf_status
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core.cad.view_details import _cell_lines
from bridgerepair.core.qty_table import build_repair_qty_rows
from bridgerepair.core.sheet_layout import _char_w


def _many(n=9):
    out = []
    for i in range(n):
        a = _ann(f'a{i}', 'plan', 1 + i % 6, 2 + i, f'No.{i + 1}')
        a.method = f'第{i % 3 + 1}種工法：' + '敲除鬆動混凝土後除銹並以高強度無收縮水泥砂漿修補' * (i % 3 + 1) + '，詳圖ST-9a'
        a.location_text = f'{i + 1}G{i % 5 + 1}'
        out.append(a)
    return out


def _table(anns, **kw):
    plan = _plan([(sl.BLOCK_QTY_TABLE, 0, 3, 10)])
    b = plan.blocks_on_page(0)[0]
    for k, v in kw.items():
        setattr(b, k, v)
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=anns, layout_plan=plan)
    es = [e for e in doc.modelspace() if e.dxf.layer != 'BMS-圖框']
    ents = [x for e in es for x in (e.virtual_entities() if e.dxftype() == 'INSERT' else [e])]
    return b, ents, doc, active


@pytest.mark.parametrize('kw', ({}, {'custom_scale': 0.75}))
def test_table_keeps_all_text_inside_cells(kw):
    anns = _many()
    b, ents, doc, active = _table(anns, **kw)
    texts = [e.plain_text() for e in ents if e.dxftype() in ('TEXT', 'MTEXT')]
    joined = re.sub(r'\s', '', ''.join(texts))
    rows = build_repair_qty_rows(anns)
    assert len(rows) == 3 and all(r.item_name in joined and f'{r.qty_text}{r.unit}' in joined for r in rows)
    assert '項次' in joined and '維修工法' in joined and '數量計算' in joined
    assert 'No.' not in joined and '1G1' not in joined and '…' not in joined      # 只統計數量
    # 各欄文字不跨越直線
    from bridgerepair.core.cad.page_check import _text_box
    lines = [e for e in ents if e.dxftype() == 'LINE' and abs(e.dxf.start.x - e.dxf.end.x) < 1e-6]
    assert len(lines) == 2
    y_lo, y_hi = sorted((lines[0].dxf.start.y, lines[0].dxf.end.y))
    for e in ents:
        if e.dxftype() in ('TEXT', 'MTEXT'):
            x0, y0, x1, y1 = _text_box(e)[1]
            if y1 > y_lo:
                assert y0 > y_lo and y1 < y_hi and not any(x0 < ln.dxf.start.x < x1 for ln in lines), e.plain_text()
                assert x1 < b.x + b.effective_size()[0]
    assert b.y + b.effective_size()[1] == pytest.approx(y_hi + 0.4, abs=0.02) and 'fit_h' not in b.to_dict()
    assert not cad_export.check_pages(doc, active)[0].overflows


def test_old_wide_block_shrinks_to_table():
    b, ents, *_ = _table([_ann('a', 'plan', 2, 5, 'No.1')], width=28.0)
    assert b.effective_size()[0] == sl.QTY_TABLE_W
    assert b.effective_size()[1] == b.height
    xs = sorted(round((e.dxf.start.x - 3.4) / (sl.QTY_TABLE_W - 0.8), 2) for e in ents if e.dxftype() == 'LINE' and e.dxf.start.x == e.dxf.end.x)
    assert xs == [0.1, 0.76]


def test_cell_breaks_overlong_word():
    lines = _cell_lines('A' * 60, 0.36, 4.0)
    assert ''.join(lines) == 'A' * 60 and all(sum(map(_char_w, ln)) * 0.36 <= 4.2 for ln in lines)
    assert _cell_lines('', 0.36, 4.0) == ['']


def test_table_marked_for_reexport():
    assert dxf_status.DRAW_REVISIONS[sl.BLOCK_QTY_TABLE] >= 3


def test_preview_shows_photos(tmp_path):
    pytest.importorskip('PySide6')
    from PIL import Image
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.core.cad import _state
    from bridgerepair.ui.cad_preview_render import build_page_scene
    im = Image.new('RGB', (400, 200), (200, 0, 0))
    im.paste((0, 0, 200), (200, 0, 400, 200))                   # 左紅右藍
    exif = Image.Exif()
    exif[274] = 6                                               # 需順時針轉 90°：上紅下藍
    im.save(tmp_path / 'r.jpg', exif=exif, quality=95)
    plan = _plan([])
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=[], layout_plan=plan)
    _state.PHOTOS_OUT[:] = [(0, str(tmp_path / 'r.jpg'), (20.0, 20.0, 15.0, 11.25)), (0, str(tmp_path / 'none.jpg'), (0, 0, 5, 5)), (1, 'x', (0, 0, 1, 1))]
    assert len(cad_export.page_photos(0)) == 2
    for dark in (False, True):
        sc = build_page_scene(doc, active, 0, dark=dark, photos=cad_export.page_photos(0))
        img = sc.render(1588, 1108)
        at = lambda x, y: img.pixelColor(int(x * 20), int((active.sheet_height_m - y) * 20))  # noqa: E731
        assert at(27.5, 29).red() > 150 and at(27.5, 22).blue() > 150              # 方向正確、等比置中
        assert at(21, 25).red() == at(21, 25).blue() or dark                        # 兩側留白
        assert at(50, 50).name() == ('#111827' if dark else '#ffffff')


def test_builder_records_photo_boxes(tmp_path):
    from PIL import Image

    from bridgerepair.core.cad.sheet import _SheetBuilder
    from bridgerepair.core.cad import _state
    Image.new('RGB', (40, 30)).save(tmp_path / 'a.jpg')
    b = _SheetBuilder(None, '橋', {**BRIDGE, 'spans': '3'}, layout_plan=_plan([]))
    _state.PHOTOS_OUT.clear()
    b._note_from = []
    b._own(sl.LayoutBlock(id='p', kind=sl.BLOCK_PHOTO, label='', page=2))
    assert b._place_image(tmp_path / 'a.jpg', (1, 2, 3, 4)) is False
    assert cad_export.page_photos(2) == [(str(tmp_path / 'a.jpg'), (1, 2, 3, 4))]
