"""v10.20：施工方式「僅上構維修」。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core.budget import assumed as a  # noqa: E402
from bridgerepair.core.budget import barrier  # noqa: E402
from bridgerepair.core.budget import duration as du  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from .test_v1000 import FIX, REPAIR, bridge, project  # noqa: E402

GEAR = {a.BOAT_ITEM, a.RAFT_ITEM, a.TRUCK_ITEM, a.LOW_BED, a.SCAFFOLD_ITEM}
names = lambda p, b: {r.item for r in a.suggest(p, b)}  # noqa: E731


@pytest.mark.parametrize('where', du.VENDORS)
def test_top_only(where):
    p = project(where)
    b = bridge(REPAIR, work={'access': du.TOP, 'picked': True})             # 自己選：有修補也不編船機
    assert a.access_of(b, where) == du.work_of(b, where).access == du.TOP and not (GEAR | {a.CRANE}) & names(p, b) and a.MORTAR in names(p, b)
    for rows in ([m.Row('橋面清理費', '1')], [m.Row(FIX, '1', '1', 'S1橋護欄')], barrier.rows(p.contract, 'TYPE-B', barrier.GENERAL, '14', no='1', component='S1橋護欄')):
        b = bridge(*rows)
        assert a.access_of(b, where) == du.work_of(b, where).access == du.TOP and not GEAR & names(p, b)
    assert a.CRANE in names(p, b)                                           # 護欄重作吊裝仍要吊卡車
    b.work = {'access': du.BOAT}                                            # 舊版估算工期存的預設值不算選過
    assert a.access_of(b, where) == du.TOP and not GEAR & names(p, b)
    b.work['picked'] = True
    assert a.access_of(b, where) == du.work_of(b, where).access == du.BOAT and a.BOAT_ITEM in names(p, b)
    assert a.access_of(m.BridgeBudget(), where) != du.TOP and a.access_of(bridge(REPAIR), where) != du.TOP
    p.assumed = [m.Row(a.FLAG, '3'), m.Row(a.BOAT_ITEM, '5')]                # 常用組合內的船機也不帶入
    assert a.BOAT_ITEM not in names(p, bridge(m.Row('橋面清理費', '1'))) and a.FLAG in names(p, bridge(m.Row('橋面清理費', '1')))
    e = du.estimate(du.Work(du.TOP, 20), where, du.rates_of(p, where))
    assert e.repair >= 3 and '橋面' in e.notes[0]


def test_menus(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    from bridgerepair.ui.duration_dialog import DurationDialog
    fs = [tmp_path / '北港' / n for n in ('01.甲橋', '02.乙橋')]
    m.save_bridge(fs[0], bridge(REPAIR))
    m.save_bridge(fs[1], bridge(m.Row(FIX, '1', '1', 'S1橋護欄')))
    panel = bp.BudgetPanel(project('北港'), [bp.BudgetBridge(str(i), f.name, f) for i, f in enumerate(fs)], fs[0].parent, tmp_path)
    has = lambda n: n in [r.item for r in panel.budget.assumed]  # noqa: E731
    assert has(a.RAFT_ITEM) and panel.access_box.findText(du.TOP) == 6
    panel.access_box.setCurrentText(du.TOP)
    assert not has(a.RAFT_ITEM) and not has(a.CRANE) and has(a.FLAG) and panel.save() and m.load_bridge(fs[0]).work['access'] == du.TOP
    panel.bridge_table.setCurrentCell(1, 1)
    assert panel.access_box.currentText() == du.TOP and not has(a.RAFT_ITEM)
    dlg = DurationDialog('乙橋', panel.budget, panel.project)
    assert dlg.access_box.currentText() == du.TOP and dlg.estimate.total
    dlg.accept()
    assert 'access' not in panel.budget.work                                # 自動判斷的不存：之後加了主梁修補會改回膠筏船
    panel.budget.direct.append(m.Row(FIX, '5', '2', 'S1主梁'))
    assert a.access_of(panel.budget, '北港') == du.RAFT
    dlg = DurationDialog('乙橋', panel.budget, panel.project)
    dlg.access_box.setCurrentText(du.TOP)
    dlg.accept()
    assert a.access_of(panel.budget, '北港') == du.TOP and app is not None
