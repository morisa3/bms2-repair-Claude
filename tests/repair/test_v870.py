"""v8.70：微調內容可刪除多餘的尺寸。"""
from __future__ import annotations

import io

import ezdxf
import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.page_check import collect_pages

from .test_v480 import BRIDGE

ANNS = [DefectAnnotation(id=i, view='plan', span_index=1, x=4.05, y=y, width=1.2, height=2.0, target_no='No.2') for i, y in (('a', 5.0), ('b', 12.0))]


def _build(tweaks=None, kind=sl.BLOCK_PLAN_LOWER, **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3)
    lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='圖', x=6, y=10, width=24, height=30, ref=1, tweaks=tweaks or {}, **kw),
                  sl.LayoutBlock(id='q', kind=sl.BLOCK_PLAN_UPPER, label='圖', x=45, y=10, width=13, height=26, ref=2)]
    doc, act = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=ANNS, layout_plan=lay)
    return doc, act, {e['key']: e for e in cad_export.page_elements(doc, act, 'p')}


def _numbers(els):
    return sorted(e['text'] for e in els.values() if e['text'].isdigit())


def _ink(doc, act, bid):
    return collect_pages(doc, act)[0][bid].marks


@pytest.mark.parametrize('kw', [{}, {'rotation': 90}])
def test_delete_one_defect_dim(kw):
    doc, act, els = _build(**kw)
    p_ink, q_ink = _ink(doc, act, 'p'), _ink(doc, act, 'q')                 # 屬於哪個圖塊只記最近一次建立的 DXF
    key = next(k for k, e in els.items() if k.startswith('dim:a:h'))
    assert els[key]['hide'] == 'dim:a:h' and els[key]['segments'] == 1
    doc2, act2, b = _build({'dim:a:h': {'hide': True}}, **kw)
    left = _numbers(els)
    left.remove('120')
    assert _numbers(b) == left and key not in b and key.replace(':a:', ':b:') in b
    assert _ink(doc2, act2, 'q') == q_ink                     # 後面的圖塊仍認得自己的內容
    assert len(_ink(doc2, act2, 'p')) == len(p_ink) - 6
    buf = io.StringIO()
    doc2.write(buf)
    buf.seek(0)
    assert not ezdxf.read(buf).audit().errors


def test_chain_segment_or_whole_line():
    _d, _a, els = _build()
    line = next(k for k, e in els.items() if k.startswith('dim:h') and e['segments'] > 2)
    seg = next(e for k, e in els.items() if e.get('hide', '').startswith(line + '/1:'))
    _d, _a, b = _build({seg['hide']: {'hide': True}})
    left = _numbers(els)
    left.remove(seg['text'])
    assert _numbers(b) == left and b[line]['segments'] == els[line]['segments'] - 1
    again = next(e for e in b.values() if e.get('hide', '').startswith(line + '/2:'))
    assert again['hide'] == next(e['hide'] for e in els.values() if e.get('hide', '').startswith(line + '/2:'))       # 刪除後其他段的代號不變
    _d, _a, c = _build({line: {'hide': True}})
    assert line not in c and len(_numbers(c)) == len(_numbers(els)) - els[line]['segments']
    wrong = seg['hide'].rsplit(':', 1)[0] + ':999'
    assert _numbers(_build({wrong: {'hide': True}})[2]) == _numbers(els)    # 數字已改變者不誤刪


def test_scaled_block_and_moved_dim_restores_in_place():
    kw = dict(kind=sl.BLOCK_SECTION, custom_scale=0.5)
    _d, _a, els = _build(**kw)
    key = next(k for k in els if k.startswith('dim:v'))
    _d, _a, b = _build({els[key]['hide']: {'hide': True}}, **kw)
    assert key not in b
    blk = sl.LayoutBlock(id='x', kind=sl.BLOCK_SECTION, label='')
    blk.set_tweak(key, dx=1.0)
    blk.set_tweak(key, hide=True)
    assert cad_export.hidden_dims(sl.LayoutBlock.from_dict(blk.to_dict())) == [key]
    blk.set_tweak(key, hide=False)
    assert blk.tweaks == {key: {'dx': 1.0}}


def test_composer_delete_key_undo_and_restore():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3)
    lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='圖', x=8, y=10, width=24, height=30, ref=1)]
    c.set_bridge_context(bridge_name='橋', full_width_m=9, span_length_m=20, span_count=3, photos=[], saved_plan=lay)
    c.set_cad_preview_source(data=None, excel_values=BRIDGE, annotations=ANNS)
    c._selected_id = 'p'
    c.set_tweaking(True)
    delete = lambda: c.canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))      # noqa: E731
    c.canvas._element = 'title'
    delete()
    assert not c.plan().blocks[0].tweaks                                    # 只有尺寸可以刪除
    c.canvas._element = next(k for k, e in ((e['key'], e) for e in c.canvas._elements) if e.get('hide') == 'dim:a:v' and e['text'])
    delete()                                                                # 點數字也能刪整道
    c.refresh_cad_preview()
    assert c.canvas.element('dim:a:v-') is None and c.canvas.element('dim:b:v-')
    c.undo()
    assert not c.plan().blocks[0].tweaks
    c.redo()
    c.restore_dims(c.plan().blocks[0])
    c.refresh_cad_preview()
    assert not c.plan().blocks[0].tweaks
    c.deleteLater()


def test_side_dims_of_abutment_elevation_are_aligned():
    from bridgerepair.core.cad import _state

    def lines(*anns):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
        lay.blocks = [sl.LayoutBlock(id='s', kind=sl.BLOCK_SECTION_ABUT, label='圖', x=6, y=10, width=24, height=12, ref=1)]
        cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=list(anns), layout_plan=lay)
        return {d.owner or d.label: round(d.v, 3) for d in _state.DIMS if d.block == 's' and not d.horiz}

    def ann(i, x, side):
        return DefectAnnotation(id=i, view='section', x=x, y=0.2, width=0.4, height=0.45, target_no='No.1', output_group='A1', dim_v_pos=side)
    at = lines()
    assert at['20'] == at['170'] > at['85']                     # 板厚與梁高同一條線
    both = lines(ann('d', 0.0, 'left'), ann('e', 8.6, 'right'))
    assert both['d'] == both['85'] == at['85']                  # 左側護欄高與缺失尺寸也齊平
    assert both['e'] == pytest.approx(both['170'] + 0.7)        # 與梁高範圍重疊者往外一層
