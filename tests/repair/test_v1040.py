"""v10.40：橋下淨高不足 1.8 m 時的施工方式。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core.budget import assumed as a  # noqa: E402
from bridgerepair.core.budget import duration as du  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402

from .test_v1000 import FIX, REPAIR, bridge, project  # noqa: E402

GEAR = {a.BOAT_ITEM, a.TRUCK_ITEM, a.LOW_BED, a.SCAFFOLD_ITEM, a.CRANE}
names = lambda p, b: {r.item for r in a.suggest(p, b)}  # noqa: E731


@pytest.mark.parametrize('text,douliu,note', [
    ('1.5', du.HAND, '工作船'), ('1.79m', du.HAND, '工作船'), ('約１．２', du.HAND, '工作船'), ('P1:1.2m/P2:1.5m', du.HAND, '工作船'),
    ('1.8', du.SCAFFOLD, ''), ('2.4', du.SCAFFOLD, ''), ('', du.SCAFFOLD, ''), ('P1:3.2m/P2:1.5m', du.SCAFFOLD, '的位置')])
def test_default_by_clearance(text, douliu, note):
    b = bridge(REPAIR, clearance=text)
    assert a.access_of(b, '斗六') == douliu and a.access_of(b, '北港') == du.BOAT            # 北港過去淨高 1.6 m 也是用工作船
    got = du.access_note(b, douliu)
    assert note in got and bool(got) == bool(note)
    assert (a.SCAFFOLD_ITEM in names(project('斗六'), b)) == (douliu == du.SCAFFOLD)
    if douliu == du.HAND:
        assert not GEAR & names(project('斗六'), b) and du.work_of(b).access == du.HAND


def test_chosen_way_is_kept():
    b = bridge(REPAIR, clearance='1.5', work={'access': du.SCAFFOLD, 'picked': True})
    assert a.access_of(b, '斗六') == du.SCAFFOLD and '無法安裝施工架' in du.access_note(b, du.SCAFFOLD)
    b.work['access'] = du.BOAT
    assert a.BOAT_ITEM in names(project('斗六'), b) and not du.access_note(b, du.BOAT)
    b = bridge(REPAIR, clearance='3', work={'access': du.HAND, 'picked': True})           # 淨高足夠也可自行選人工
    assert not GEAR & names(project('北港'), b) and a.MORTAR in names(project('北港'), b)
    top = bridge(m.Row(FIX, '1', '1', 'S1橋護欄'), clearance='1.5')
    assert a.access_of(top, '斗六') == du.TOP and not du.access_note(top, du.TOP)
    for v in du.VENDORS:
        assert du.estimate(du.Work(du.HAND, 20), v, du.rates_of(project(v), v)).notes == [f'{v}沒有人工直接修補鋼筋外露的資料，這是暫估值']


def test_panel_follows_clearance(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    from bridgerepair.ui.duration_dialog import DurationDialog
    f = tmp_path / '斗六' / '01.甲橋'
    m.save_bridge(f, bridge(REPAIR))
    panel = bp.BudgetPanel(project('斗六'), [bp.BudgetBridge('k', '甲橋', f, '', '2.4')], f.parent, tmp_path)
    has = lambda n: n in [r.item for r in panel.budget.assumed]  # noqa: E731
    assert has(a.SCAFFOLD_ITEM) and '⚠' not in panel.assumed_table.note_lbl.text()
    panel.clear_edit.setText('1.5')
    panel.clear_edit.editingFinished.emit()
    assert not has(a.SCAFFOLD_ITEM) and panel.access_box.currentText() == du.HAND and '水流較大' in panel.assumed_table.note_lbl.text()
    dlg = DurationDialog('甲橋', panel.budget, panel.project)
    assert dlg.access_box.currentText() == du.HAND and '水流' in dlg.notes.text()
    dlg.accept()
    assert 'access' not in panel.budget.work
    panel.access_box.setCurrentText(du.BOAT)
    assert has(a.BOAT_ITEM) and '⚠' not in panel.assumed_table.note_lbl.text()
    panel.access_box.setCurrentText(du.SCAFFOLD)
    assert has(a.SCAFFOLD_ITEM) and '無法安裝' in panel.assumed_table.note_lbl.text()
    panel.resize(1500, 860)
    panel.show()
    app.processEvents()
    assert panel.bridge_table.width() >= 380                # 提醒不擠壓左側清單
    panel.budget.assumed[0].expr = '99'                     # 改過的表格不換，但提醒仍更新
    panel.access_box.setCurrentText(du.HAND)
    assert has(a.SCAFFOLD_ITEM) and '無法安裝' not in panel.assumed_table.note_lbl.text() and app is not None
