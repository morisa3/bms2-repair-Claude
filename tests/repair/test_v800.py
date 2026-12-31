"""v8.00：出圖排版混入別座橋內容的偵測與清除、換橋時清掉舊實圖。"""
import json

import pytest

from bridgerepair.core import dxf_status, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.layout_owner import clean_foreign, find_foreign, owner_key

A, B, C = owner_key('北港', '過港橋'), owner_key('斗六', '馬光二號橋-鄉'), owner_key('斗六', '三和橋-631')
ALL = (A, B, C, owner_key('北港', '東湖橋(原湖東橋)'))
CTX = {'full_width_m': 9.0, 'span_length_m': 20.0}
NOTE = '說明:\n  1.依實作數量結算。\n  2.本橋維修構件為S2~S4主梁、S4橋\n面板。\n  3.單位為cm。'


def _plan(**kw):
    return layout_catalog.build_initial_layout(**CTX, span_count=kw.pop('span_count', 1), scale=100)


def test_owner_is_saved_and_does_not_affect_dxf_status():
    p = _plan()
    before = dxf_status.layout_digest(p.to_dict())
    p.owner = A
    assert sl.SheetLayoutPlan.from_dict(json.loads(json.dumps(p.to_dict()))).owner == A
    assert dxf_status.layout_digest(p.to_dict()) == before


def test_detects_by_owner_title_and_note():
    p = _plan()
    assert find_foreign(p, B, ALL, 1) is None
    p.owner = A
    assert find_foreign(p, B, ALL, 1).bridges == ('過港橋',)
    p.owner = owner_key('斗六', '改名前的橋')                      # 不在總表＝橋改過名
    assert find_foreign(p, B, ALL, 1) is None
    p.owner = ''
    p.blocks[1].custom_title = '過港橋平面示意圖'
    assert find_foreign(p, B, ALL, 1).titles == {p.blocks[1].id: '過港橋平面示意圖'}
    p.blocks[1].custom_title = ''
    p.notes_text = NOTE
    assert 'S2~S4' in find_foreign(p, B, ALL, 1).note
    assert find_foreign(p, B, ALL, 4) is None and find_foreign(p, B, ALL, 0) is None   # 跨數足夠或未填
    p.owner = B
    assert find_foreign(p, B, ALL, 1) is None                      # 使用者已確認


@pytest.mark.parametrize('title', ['馬光二號橋修復平面圖', 'A1橋台修復立面圖', '1G1主梁左側圖', '馬光二號橋（鄰過港橋）'])
def test_own_or_plain_titles_are_not_flagged(title):
    p = _plan()
    p.blocks[1].custom_title = title
    p.notes_text = '說明:\n1.本橋維修構件為1G1、1G8主梁，詳ST-9a、S-1。'
    assert find_foreign(p, B, ALL, 1) is None


def test_clean_keeps_own_layout():
    p = _plan(span_count=1)
    p.page_count, p.notes_text = 3, NOTE
    upper = next(b for b in p.blocks if b.kind == sl.BLOCK_PLAN_UPPER)
    upper.visible, upper.page, upper.x = True, 2, 7.5
    p.blocks.append(sl.LayoutBlock(id='plan_upper_all', kind=sl.BLOCK_PLAN_UPPER_ALL, label='', page=1, custom_title='過港橋平面示意圖'))
    clean_foreign(p, find_foreign(p, B, ALL, 1), B, 1)
    assert p.notes_text == '說明:\n  1.依實作數量結算。\n  2.單位為cm。'
    assert p.page_count == 2 and (upper.visible, upper.page, upper.x) == (True, 1, 7.5)
    assert not p.blocks[-1].visible and not p.blocks[-1].custom_title
    assert p.owner == B and find_foreign(p, B, ALL, 1) is None


def test_composer_bar_and_stale_image(qtbot=None):
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    app = QApplication.instance() or QApplication([])
    c = SheetLayoutComposer()
    calls, saved = [], []
    c.backup_layout = lambda: calls.append(1) or True
    c.layout_changed.connect(saved.append)
    c.set_owner_context(A, ALL, 4)
    c.set_bridge_context(bridge_name='過港橋', **CTX, span_count=4)
    assert c.plan().owner == A and c.foreign_bar.isHidden()
    c.canvas.set_cad_preview(QImage(10, 10, QImage.Format.Format_RGB32), [], enabled=True)
    c.set_owner_context(A, ALL, 4)
    assert c.canvas._cad_image is not None                         # 同一座橋重新整理不清
    c.set_owner_context(B, ALL, 1)
    assert c.canvas._cad_image is None
    bad = _plan()
    bad.notes_text = NOTE
    c.set_bridge_context(bridge_name='馬光二號橋-鄉', **CTX, saved_plan=bad)
    assert not c.foreign_bar.isHidden() and not c.plan().owner
    c.backup_layout = lambda: False                                # 備份失敗不變更
    c.resolve_foreign('reset')
    assert c.plan() is bad and bad.notes_text == NOTE and not saved
    c.backup_layout = lambda: calls.append(1) or True
    c.resolve_foreign('reset')
    assert calls and c.plan().notes_text == '' and c.plan().owner == B and c.foreign_bar.isHidden() and len(saved) == 1
    c.undo()                                                       # 退回清除前的內容時，提醒也要回來
    assert c.plan().notes_text == NOTE and not c.plan().owner and not c.foreign_bar.isHidden()
    c.redo()
    assert c.plan().owner == B and c.foreign_bar.isHidden()
    c.deleteLater()
    app.processEvents()


def test_export_check_lists_foreign_content():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.export_check_dialog import ExportCheckDialog, ExportReport
    app = QApplication.instance() or QApplication([])
    assert not ExportReport().needs_confirm
    report = ExportReport(foreign='圖名「過港橋平面示意圖」')
    assert report.needs_confirm
    dlg = ExportCheckDialog(report)
    assert '別座橋' in dlg.tree.topLevelItem(0).text(0) and '過港橋' in dlg.tree.topLevelItem(0).child(0).text(0)
    dlg.deleteLater()
    app.processEvents()
