"""v10.40：橋下淨高不足 1.8 m 時的施工方式。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core.budget import assumed as a  # noqa: E402
from bridgerepair.core.budget import duration as du  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402

from .test_v1000 import FIX, REPAIR, bridge, project  # noqa: E402

GEAR = {a.BOAT_ITEM, a.RAFT_ITEM, a.TRUCK_ITEM, a.LIFT_ITEM, a.LOW_BED, a.SCAFFOLD_ITEM, a.CRANE}
names = lambda p, b: {r.item for r in a.suggest(p, b)}  # noqa: E731


@pytest.mark.parametrize('text,douliu,note', [
    ('1.5', du.HAND, '膠筏船'), ('1.79m', du.HAND, '膠筏船'), ('約１．２', du.HAND, '膠筏船'), ('P1:1.2m/P2:1.5m', du.HAND, '膠筏船'),
    ('1.8', du.SCAFFOLD, ''), ('2.4', du.SCAFFOLD, ''), ('', du.SCAFFOLD, ''), ('P1:3.2m/P2:1.5m', du.SCAFFOLD, '的位置')])
def test_default_by_clearance(text, douliu, note):
    b = bridge(REPAIR, clearance=text)
    assert a.access_of(b, '斗六') == douliu and a.access_of(b, '北港') == (du.RAFT if douliu == du.HAND else du.BOAT)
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


def test_lift_truck():
    """v10.50：高空作業車。"""
    b = bridge(REPAIR, clearance='4.6', work={'access': du.LIFT, 'picked': True})
    assert not du.access_note(b, du.LIFT) and du.work_of(b).access == du.LIFT
    b.clearance = '1.5'
    assert '無法使用高空作業車' in du.access_note(b, du.LIFT)
    assert du.work_of(m.BridgeBudget(direct=[REPAIR], assumed=[m.Row(a.LIFT_ITEM, '10')])).access == du.LIFT        # 讀回的舊檔依機具判斷
    assert du.estimate(du.Work(du.LIFT, 13.5), '斗六', du.DEFAULTS['斗六']).repair == 10


def test_raft_for_narrow_space():
    """v10.50：一般工作船與 CTR 膠筏船分開。"""
    p, b = project('北港'), bridge(REPAIR, clearance='1.6')
    got = names(p, b)
    assert a.RAFT_ITEM in got and a.BOAT_ITEM not in got and 'CTR膠筏船' in du.access_note(b, du.RAFT)
    for item, way in ((a.RAFT_ITEM, du.RAFT), (a.BOAT_ITEM, du.BOAT)):                       # 讀回的舊檔依船種判斷
        assert du.work_of(m.BridgeBudget(direct=[REPAIR], assumed=[m.Row(item, '10')])).access == way
    b.clearance = 'P1:3.2m/P2:1.5m'
    assert a.access_of(b, '北港') == du.BOAT and '膠筏船' in du.access_note(b, du.BOAT)
    p.assumed = [m.Row(a.FLAG, '3'), m.Row(a.BOAT_ITEM, '5')]                                 # 常用組合有另一種船時不重複編
    b.work = {'access': du.RAFT, 'picked': True}
    assert a.RAFT_ITEM in names(p, b) and a.BOAT_ITEM not in names(p, b) and not du.access_note(b, du.RAFT)
    assert any('CTR膠筏船數量請填 2*工期' in n for n in du.estimate(du.Work(du.RAFT, 20), '北港', du.DEFAULTS['北港']).notes)
