"""v9.20.002：文字斷行依 ZWCAD 的標楷體實際字寬（全形 1.40、半形 0.70 倍字高）。"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from ezdxf.fonts.font_measurements import FontMeasurements

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import REPAIR_TYPE_CLEAN, DefectAnnotation
from bridgerepair.core.cad.callout_text import wrap_text_lines
from bridgerepair.core.cad.page_check import owner_at
from bridgerepair.core.cad.primitives import fit_photo_caption
from bridgerepair.core.cad.view_details import _cell_lines, _QTY_FRACS
from bridgerepair.ui.cad_fonts import cad_measurements

BASE = {'spans': '1', 'length': '15', 'full_width': '8.5', 'width_min': '7.5', 'girder_count': '3', 'girder_type': 'T型梁', 'girder_height': '0.9',
        'girder_width': '0.4', 'cantilever_width': '1', 'inner_slab_width': '2.65', 'deck': '0.3', 'railing': '1.0'}


def cad_w(text, h):
    return sum(1.4 if ord(c) > 0x2E7F else 0.7 for c in text) * h


def _mtexts(kind, anns):
    lay = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15)
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='圖', x=6, y=10, width=14, height=24)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', dict(BASE), scale=100, annotations=anns, layout_plan=lay)
    return [e for i, e in enumerate(doc.modelspace()) if owner_at(i)[0] == 's' and e.dxftype() == 'MTEXT']


def test_cad_does_not_break_the_prepared_lines_again():
    clean = DefectAnnotation(id='c', view='plan_upper', x=0.5, y=0, width=7.5, height=15, repair_type=REPAIR_TYPE_CLEAN, target_no='No.1')
    spall = DefectAnnotation(id='s', view='plan', x=1, y=5, width=1, height=1, target_no='No.2', component_code='1S1-1')
    found = _mtexts(sl.BLOCK_PLAN_UPPER, [clean]) + _mtexts(sl.BLOCK_PLAN_LOWER, [spall])
    assert len(found) >= 2
    for e in found:
        for ln in e.plain_text().split('\n'):
            assert e.dxf.width == 0 or cad_w(ln, e.dxf.char_height) <= e.dxf.width, ln
    note = next(e for e in found if 'No.1' in e.plain_text())
    assert max(cad_w(ln, note.dxf.char_height) for ln in note.plain_text().split('\n')) < 7.5        # 在兩側護欄之間


@pytest.mark.parametrize('name', ['橋面、橋台、護欄洩水孔泥沙及伸縮縫清理', '混凝土剝落(鋼筋裸露)修補並於表面塗布防蝕材料及滲透結晶防水材'])
def test_quantity_table_text_stays_in_its_column(name):
    room = 16.2 * _QTY_FRACS[1] - 0.5
    lines = _cell_lines(name, 0.36, room)
    assert ''.join(lines) == name and all(cad_w(ln, 0.36) <= room + 0.51 for ln in lines)
    assert len(lines) == (1 if len(name) < 20 else 2)


def test_photo_caption_shrinks_before_it_wraps():
    assert fit_photo_caption('%%U橋頭近照', 15.0, 1.0) == ('%%U橋頭近照', 0.6)
    cap = '%%UNo.4 1D1-3,2-1,2,3-1~4 橫隔梁鋼筋外露02'
    text, h = fit_photo_caption(cap, 15.0, 1.0)
    assert text == cap and 0.45 <= h < 0.6 and cad_w(cap[3:], h) <= 15.0
    text, h = fit_photo_caption('%%U' + '橫隔梁鋼筋外露' * 6, 15.0, 1.0)
    assert h == 0.45 and '\n' in text and all(ln.startswith('%%U') for ln in text.split('\n'))


def test_punctuation_never_starts_a_line():
    for w in range(4, 14):
        assert not any(ln.startswith(('，', '、', '。')) for ln in wrap_text_lines('混凝土剝落修補，詳圖、說明。', w, len))


def test_general_note_fits_its_frame():
    text = '1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。'
    lines = sl.wrap_note(text, 0.55, 21.0).split('\n')
    assert len(lines) > 1 and ''.join(lines) == text and all(cad_w(ln, 0.55) <= 21.0 for ln in lines)


def test_preview_font_uses_cad_size_for_kaiu_only():
    m = FontMeasurements(0.0, 200.0, 120.0, 50.0)

    def font(name):
        return SimpleNamespace(font=SimpleNamespace(reader=SimpleNamespace(file=SimpleNamespace(name=name))), get_glyph_width=lambda _c: 256.0)

    got = cad_measurements(font('C:/Windows/Fonts/kaiu.ttf'), m)
    assert 256.0 / got.cap_height == pytest.approx(1.4) and got.baseline == 0.0
    assert cad_measurements(font('mingliu.ttc'), m) == m


def test_note_frame_height_matches_the_generated_note():
    from bridgerepair.core.cad.sheet import _dynamic_general_note
    ann = DefectAnnotation(id='s', view='plan', x=1, y=5, width=1, height=1, target_no='No.2', component_code='1S1-1')
    lay = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15)
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', dict(BASE), scale=100, annotations=[ann], layout_plan=lay)
    blk = lay.block_of(sl.BLOCK_NOTES)
    if not blk.visible:
        blk.visible = True
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', dict(BASE), scale=100, annotations=[ann], layout_plan=lay)
    mt = next(e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('說明'))
    n = mt.plain_text().count('\n') + 1
    assert mt.plain_text().replace('\n', '').replace(' ', '') == _dynamic_general_note([ann]).replace('\n', '').replace(' ', '')
    assert lay.auto_note and 'auto_note' not in lay.to_dict() and blk.height >= 0.55 * (1 + (n - 1) * 1.67)


def test_confirming_the_generated_note_does_not_freeze_it():
    from PySide6.QtWidgets import QApplication
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    app = QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    lay = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15)
    c.set_plan(lay)
    c.plan().auto_note = '說明:\n  1.依缺失產生'
    c.apply_notes(c.plan().general_note)
    assert app and c.plan().notes_text == ''
    c.apply_notes('說明:\n  1.自訂')
    assert c.plan().general_note == '說明:\n  1.自訂'
    c.deleteLater()


def test_overflow_check_measures_the_text_not_its_box():
    import ezdxf
    from bridgerepair.core.cad.package import _mtext_box_model
    from bridgerepair.core.cad.primitives import _add_mtext, _setup_doc
    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    cap = '%%UNo.3 3G3鋼筋外露01'
    x0, _y0, x1, _y1 = _mtext_box_model(_add_mtext(doc.modelspace(), cap, 0, 0, 0.6, width=16.5, attachment_point=1))
    assert x0 == 0 and x1 == pytest.approx(cad_w(cap[3:], 0.6))
    long = _mtext_box_model(_add_mtext(doc.modelspace(), '鋼' * 40, 0, 0, 0.6, width=16.5, attachment_point=1))
    assert long[2] == 16.5 and long[3] - long[1] > 1.2


@pytest.mark.parametrize('cap,bad', [('%%UNo.3 3G3鋼筋外露01', False), ('%%U' + '鋼' * 24, True)])
def test_caption_in_the_last_photo_column(cap, bad):
    import ezdxf
    from bridgerepair.core.cad.package import audit_dxf_page_overflows
    from bridgerepair.core.cad.primitives import _add_mtext, _setup_doc
    lay = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15)
    ox, oy = lay.model_origin_of_page(0)
    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    _add_mtext(doc.modelspace(), cap, ox + lay.draw_rect[2] - 15.0, oy + 30, 0.6, width=16.5, attachment_point=1)      # 照片框寬 15，貼齊黃框右緣
    assert [h['reason'] for h in audit_dxf_page_overflows(doc, lay, 0)] == (['超出黃框右緣'] if bad else [])
