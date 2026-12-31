"""v7.00：局部斷面圖的圖名、註解、構件名稱可編輯，畫面、存檔與 DXF 一致；修復示意圖的註解在圖塊寬度內換行。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPixmap

from .test_v480 import BRIDGE, sd  # noqa: F401

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.local_detail import KEY_GIRDER, KEY_SLAB, note_with_sizes


def _edit(monkeypatch, **vals):
    from bridgerepair.ui import detail_text_dialog as m
    seen = []

    def fake_exec(dlg):
        seen.append((dlg.title_edit.text(), dlg.note_edit.toPlainText(), {k: e.text() for k, e in dlg.label_edits.items()}))
        if vals.get('reset'):
            dlg.reset_btn.click()
        if 'title' in vals:
            dlg.title_edit.setText(vals['title'])
        if 'note' in vals:
            dlg.note_edit.setPlainText(vals['note'])
        for k, v in vals.get('labels', {}).items():
            dlg.label_edits[k].setText(v)
        return True
    monkeypatch.setattr(m.DetailTextDialog, 'exec', fake_exec)
    return seen


def _shown(w, key):
    return next(d for d in w.local_detail_canvas.drawings() if d.key == key)


def _texts(plan):
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[], layout_plan=plan)
    msp = doc.modelspace()
    return [e.dxf.text for e in msp.query('TEXT')], [e.plain_text().replace('\n', '') for e in msp.query('MTEXT')], msp


def test_edit_updates_screen_layout_and_dxf(sd, monkeypatch):  # noqa: F811
    sd._local_detail_chks[KEY_GIRDER].setChecked(True)
    plan = sd.layout_composer.plan()
    old = _shown(sd, KEY_GIRDER).note
    size = old[old.index('平均'):old.index('cm') + 2]
    seen = _edit(monkeypatch, title='G1梁修補詳圖', note=f'註:側面修補{size}，\n現場確認。', labels={'主梁': 'G1主梁'})
    sd.edit_detail_text(KEY_GIRDER)
    assert seen[0][1] == old and seen[0][2]['主梁'] == '主梁'
    d = _shown(sd, KEY_GIRDER)
    assert d.title == 'G1梁修補詳圖' and '現場確認' in d.note and 'G1主梁' in [t for *_x, t in d.labels]
    sd._local_bend_spins[KEY_GIRDER].setValue(35)                                # 註解的長度跟著更新
    assert '平均35cm，\n現場確認' in _shown(sd, KEY_GIRDER).note
    item = next(i for i in layout_catalog.drawing_catalog(1, [], local_details={KEY_GIRDER: ''}) if i.kind == sl.BLOCK_LOCAL_DETAIL)
    layout_catalog.place_drawing(plan, item, 0)
    rt = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    lines, notes, _ = _texts(rt)
    assert '%%UG1梁修補詳圖' in lines and 'G1主梁' in lines and any('平均35cm，現場確認' in n for n in notes)
    # 再開啟顯示目前文字；恢復預設後不留設定
    seen = _edit(monkeypatch, reset=True)
    sd.edit_detail_text(KEY_GIRDER)
    assert seen[0][0] == 'G1梁修補詳圖' and '35cm' in seen[0][1]
    assert plan.detail_texts == {} and 'detail_texts' not in plan.to_dict() and _shown(sd, KEY_GIRDER).title.startswith('主梁橫斷面')


def test_title_field_in_layout_page_stays_in_sync(sd, monkeypatch):  # noqa: F811
    lc = sd.layout_composer
    sd._local_detail_chks[KEY_SLAB].setChecked(True)
    item = next(i for i in layout_catalog.drawing_catalog(1, [], local_details={KEY_SLAB: ''}) if i.kind == sl.BLOCK_LOCAL_DETAIL)
    blk = layout_catalog.place_drawing(lc.plan(), item, 0)
    lc._selected_id = blk.id
    _edit(monkeypatch, title='甲', note='')
    lc._on_block_double_clicked(blk.id)
    assert blk.custom_title == '甲' == lc.block_title_edit.text() and _shown(sd, KEY_SLAB).note == ''
    lc.block_title_edit.setText('乙')
    lc._on_block_title_edited()
    assert _shown(sd, KEY_SLAB).title == '乙' and _shown(sd, KEY_SLAB).note == ''
    lc.block_title_edit.setText('')
    lc._on_block_title_edited()
    assert _shown(sd, KEY_SLAB).title.startswith('橋面板懸臂端')


def test_double_click_card_opens_editor(sd):  # noqa: F811
    sd._local_detail_chks[KEY_GIRDER].setChecked(True)
    c = sd.local_detail_canvas
    c.resize(600, 400)
    c.render(QPixmap(600, 400))
    got = []
    c.text_edit_requested.disconnect()
    c.text_edit_requested.connect(got.append)
    pos = QPointF(300, 200)
    c.mouseDoubleClickEvent(QMouseEvent(QEvent.Type.MouseButtonDblClick, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                        Qt.KeyboardModifier.NoModifier))
    assert got == [KEY_GIRDER]


def test_repair_sketch_note_wraps_and_is_editable(sd, monkeypatch):  # noqa: F811
    plan = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    plan.blocks = []
    item = next(i for i in layout_catalog.drawing_catalog(1, []) if i.kind == sl.BLOCK_SECTION_DETAIL)
    blk = layout_catalog.place_drawing(plan, item, 0, context={'full_width_m': 9, 'girder_height_m': 1.0})
    _l, _n, msp = _texts(plan)
    note = next(e for e in msp.query('MTEXT') if '側面修補高度' in e.plain_text())
    title = next(e for e in msp.query('TEXT') if e.dxf.text.startswith('%%U主梁、橋面板修復'))
    widest = max(sum(1.1 if ord(c) > 0x2E7F else 0.58 for c in x) for x in note.plain_text().split('\n')) * note.dxf.char_height
    assert '\n' in note.plain_text() and note.dxf.insert.x + widest <= blk.x + blk.width
    assert title.dxf.align_point.x == pytest.approx(blk.x + blk.width / 2.0, abs=0.01)
    assert title.dxf.align_point.y - 1.05 > blk.y
    sd.layout_composer.set_plan(plan)
    _edit(monkeypatch, title='修復圖', note='註:H平均25cm')
    sd.edit_detail_text(sl.BLOCK_SECTION_DETAIL)
    lines, notes, _ = _texts(sl.SheetLayoutPlan.from_dict(sd.layout_composer.plan().to_dict()))
    assert '%%U修復圖' in lines and any(n.startswith('註:H平均') for n in notes)


def test_note_sizes_and_bad_saved_values():
    t = {'note': '左15cm、右20cm、間距15cm', 'note_base': '(左15cm、右20cm)'}
    assert note_with_sizes(t, '(左30cm、右25cm)') == '左30cm、右25cm、間距15cm'
    assert note_with_sizes(t, '(30cm)') == t['note'] and note_with_sizes({}, 'x') == 'x' and note_with_sizes({'note': ''}, 'x') == ''
    for raw in (None, [], {'x': {}}, {KEY_GIRDER: 3}, {KEY_GIRDER: {'labels': 1}}):
        assert sl.SheetLayoutPlan.from_dict({'detail_texts': raw}).detail_texts == {}
