"""v8.10：排版頁微調圖塊內容（文字與圖形位移、斷句）、側視圖標示梁高。"""
from __future__ import annotations

import io
import json

import ezdxf
import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, squash

from .test_v480 import BRIDGE


def _anns():
    return [DefectAnnotation(id='a', view='plan', span_index=3, x=1.0, y=5.0, width=0.5, height=1.5, target_no='No.2', component_code='3G1'),
            DefectAnnotation(id='b', view='plan', span_index=3, x=1.0, y=12.0, width=0.5, height=1.5, target_no='No.2', component_code='3G1'),
            DefectAnnotation(id='s', view='side_left', span_index=3, x=3.0, y=0.4, width=1.5, height=0.5, target_no='No.3', component_code='3G1')]


def _layout(kind, *, scale=100, **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=scale)
    size = {sl.BLOCK_SECTION_DETAIL: (12.0, 14.0)}.get(kind, (40.0, 28.0))
    lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='圖', x=6, y=12, width=size[0], height=size[1], ref=3, **kw)]
    return lay


def _build(lay, anns=()):
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=lay.scale, annotations=list(anns), layout_plan=lay)
    return doc, active


def _els(lay, anns=()):
    doc, active = _build(lay, anns)
    return doc, {e['key']: e for e in cad_export.page_elements(doc, active, 'p')}


def _shift(a, b):
    return tuple(round(q - p, 2) for p, q in zip(a['rect'], b['rect']))


def _key(els, text):
    return next(k for k, e in els.items() if text in e['text'])


def test_section_detail_graphic_and_note_move_apart():
    lay = _layout(sl.BLOCK_SECTION_DETAIL)
    _doc, a = _els(lay)
    assert {'graphic', 'title', 'note#0'} <= set(a) and a['note#0']['text'].startswith('註:')
    lay.blocks[0].set_tweak('graphic', dx=2.5)
    lay.blocks[0].set_tweak('note#0', dx=-0.6, dy=0.2)
    _doc, b = _els(lay)
    assert _shift(a['graphic'], b['graphic']) == (2.5, 0, 2.5, 0)
    assert _shift(a['note#0'], b['note#0']) == (-0.6, 0.2, -0.6, 0.2)
    assert _shift(a['title'], b['title']) == (0, 0, 0, 0)
    assert _shift(a[_key(a, 'H')], b[_key(b, 'H')]) == (2.5, 0, 2.5, 0)        # 尺寸跟著圖形


@pytest.mark.parametrize('kind,kw', [(sl.BLOCK_SIDE_LEFT, {}), (sl.BLOCK_SIDE_LEFT, {'custom_scale': 0.5}),
                                     (sl.BLOCK_PLAN_LOWER, {'rotation': 90}), (sl.BLOCK_PLAN_LOWER, {'rotation': 270, 'custom_scale': 0.75})])
def test_text_moves_in_paper_units(kind, kw):
    """縮放或旋轉的圖畫在圖塊定義內，位移仍以圖紙方向與距離計。"""
    lay = _layout(kind, **kw)
    _doc, a = _els(lay, _anns())
    key = next(k for k in a if k.startswith('t:'))
    lay.blocks[0].set_tweak(key, dx=1.2, dy=-0.7)
    _doc, b = _els(lay, _anns())
    assert _shift(a[key], b[key]) == pytest.approx((1.2, -0.7, 1.2, -0.7), abs=0.02)
    others = [k for k in a if k not in (key, 'graphic')]
    assert others and all(_shift(a[k], b[k]) == (0, 0, 0, 0) for k in others)


def test_offsets_follow_sheet_scale():
    lay = _layout(sl.BLOCK_SECTION_DETAIL, scale=50)
    _doc, a = _els(lay)
    lay.blocks[0].set_tweak('title', dy=1.0)
    _doc, b = _els(lay)
    assert _shift(a['title'], b['title'])[1] == 0.5


def test_side_tag_pier_label_and_girder_height():
    lay = _layout(sl.BLOCK_SIDE_LEFT)
    _doc, a = _els(lay, _anns())
    assert any(e['text'].startswith('梁高') for e in a.values()) and any(e['text'].startswith('板厚') for e in a.values())
    tag, pier = _key(a, 'No.3'), _key(a, '橋墩')
    lay.blocks[0].set_tweak(tag, dy=-1.5)
    lay.blocks[0].set_tweak(pier, dx=0.4)
    _doc, b = _els(lay, _anns())
    assert _shift(a[tag], b[tag])[1] == -1.5 and _shift(a[pier], b[pier])[0] == 0.4


def test_graphic_moves_callouts_together():
    lay = _layout(sl.BLOCK_PLAN_LOWER)
    doc, active = _build(lay, _anns())
    a = cad_export.page_callouts(active, 0)[0]
    lay.blocks[0].set_tweak('graphic', dx=1.0, dy=0.5)
    doc, active = _build(lay, _anns())
    b = cad_export.page_callouts(active, 0)[0]
    assert _shift(a, b) == (1.0, 0.5, 1.0, 0.5) and a['blk'] == 'p'
    mt = next(e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.2'))
    assert mt.dxf.insert.x == pytest.approx(b['at'][0] + 1.0, abs=0.01)


@pytest.mark.parametrize('rotation', [0, 90])
def test_callout_breaks_kept_per_field(rotation):
    lay, anns = _layout(sl.BLOCK_PLAN_LOWER, rotation=rotation), _anns()
    _doc, active = _build(lay, anns)
    rec = next(r for r in cad_export.page_callouts(active, 0) if r['key'] == 'No.2' or 'No.2' in r['base'])
    loc = rec['base'].split('\n')[1]
    mine = rec['text'].replace('、', '、\n', 1).replace('補，', '補，\n', 1)
    assert squash(mine) == squash(rec['base']) and mine != rec['text']
    lay.blocks[0].set_tweak(f'c:{rec["key"]}', text=mine, base=rec['base'])
    doc, active = _build(lay, anns)
    mt = next(e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.2'))
    assert mt.plain_text() == mine and mt.dxf.width == 0
    assert mine in [r['text'] for r in cad_export.page_callouts(active, 0)]
    # 位置改變：維修位置用新內容，工法的斷句保留
    anns[1].y = 14.0
    doc, _active = _build(lay, anns)
    txt = next(e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.2')).plain_text()
    assert loc not in txt and '補，\n' in txt and '14' in txt


def test_title_break_turns_into_two_lines_and_file_is_valid():
    lay = _layout(sl.BLOCK_SIDE_LEFT)
    doc, a = _els(lay, _anns())
    n = len(doc.modelspace())
    t = a['title']['text']
    lay.blocks[0].set_tweak('title', text=f'{t[:4]}\n{t[4:]}', base=t)
    doc, b = _els(lay, _anns())
    assert b['title']['text'] == f'{t[:4]}\n{t[4:]}' and b['title']['base'] == t and len(doc.modelspace()) == n
    buf = io.StringIO()
    doc.write(buf)
    again = ezdxf.read(io.StringIO(buf.getvalue()))
    assert len(again.modelspace()) == n and not again.audit().errors
    lay.blocks[0].custom_title = '另一個圖名'                       # 圖名改了：斷句不再套用
    _doc, c = _els(lay, _anns())
    assert c['title']['text'] == '另一個圖名'


def test_tweaks_saved_and_cleared():
    b = _layout(sl.BLOCK_SIDE_LEFT).blocks[0]
    assert 'tweaks' not in b.to_dict()
    b.set_tweak('title', dx=1.0)
    raw = json.loads(json.dumps(b.to_dict()))
    assert sl.LayoutBlock.from_dict(raw).tweaks == {'title': {'dx': 1.0}}
    b.set_tweak('title', dx=0.0)
    assert not b.tweaks
    assert sl.LayoutBlock.from_dict({**raw, 'tweaks': {'a': 1, 'b': {'dx': 'x'}}}).tweaks == {}


def test_aligned_side_view_graphic_is_locked():
    lay = _layout(sl.BLOCK_PLAN_LOWER, rotation=90)
    lay.blocks.append(sl.LayoutBlock(id='s', kind=sl.BLOCK_SIDE_LEFT, label='側', x=6, y=3, width=30, height=8, ref=3))
    _doc, a = _els(lay, _anns())
    assert 'graphic' not in a and 'title' in a


def test_composer_drag_nudge_undo_and_breaks(monkeypatch):
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    from bridgerepair.ui.text_break_dialog import TextBreakDialog
    app = QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    c.resize(1400, 900)
    lay = _layout(sl.BLOCK_SIDE_LEFT)
    c.set_bridge_context(bridge_name='橋', full_width_m=9, span_length_m=20, span_count=3, photos=[], saved_plan=lay)
    c.set_cad_preview_source(data=None, excel_values=BRIDGE, annotations=_anns())
    c.show()
    app.processEvents()
    c._selected_id = 'p'
    c._sync_block_inspector()
    c.tweak_btn.click()
    cv = c.canvas
    cv.grab()
    assert cv.edit_block_id() == 'p' and cv._elements
    blk = c.plan().blocks[0]
    x0, y0 = blk.x, blk.y
    tag = next(e['key'] for e in cv._elements if e['text'].startswith('No.3'))

    def mouse(t, m, btn=Qt.MouseButton.LeftButton):
        p = cv._model_to_screen(*m, cv._sheet_rect, cv._px_per_m)
        QApplication.sendEvent(cv, QMouseEvent(t, QPointF(p), QPointF(cv.mapToGlobal(p.toPoint())), btn, btn, Qt.KeyboardModifier.NoModifier))

    r = cv.element(tag)['rect']
    at = ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
    mouse(QEvent.Type.MouseButtonPress, at)
    mouse(QEvent.Type.MouseMove, (at[0] + 1.0, at[1] - 1.5))
    mouse(QEvent.Type.MouseButtonRelease, (at[0] + 1.0, at[1] - 1.5))
    assert blk.tweaks[tag] == pytest.approx({'dx': 1.0, 'dy': -1.5}) and (blk.x, blk.y) == (x0, y0)
    QApplication.sendEvent(cv, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
    assert blk.tweaks[tag]['dx'] == pytest.approx(1.1)
    c.refresh_cad_preview()
    assert cv.element(tag)['rect'][0] == pytest.approx(r[0] + 1.1, abs=0.02)
    c.undo()
    c.undo()
    assert not c.plan().blocks[0].tweaks and cv.edit_block_id() == 'p'
    # 斷句
    c.refresh_cad_preview()
    monkeypatch.setattr(c, '_ask_breaks', lambda text, auto, hint='': text.replace(' ', '\n', 1))
    c.edit_element_breaks(tag)
    c.refresh_cad_preview()
    assert '\n' in cv.element(tag)['text']
    c.reset_tweaks(c.plan().blocks[0])
    assert not c.plan().blocks[0].tweaks
    QApplication.sendEvent(cv, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert not cv.edit_block_id() and not c.tweak_btn.isChecked()
    d = TextBreakDialog('甲乙\n丙', '甲乙丙')
    ok = d.btns.button(d.btns.StandardButton.Ok)
    assert ok.isEnabled() and d.text() == '甲乙\n丙'
    d.edit.setPlainText('甲乙')
    assert not ok.isEnabled()
    d.reset_btn.click()
    assert ok.isEnabled() and d.text() == ''
    d.deleteLater()
    c.close()
    c.deleteLater()
