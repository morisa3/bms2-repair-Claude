"""v10.00：假設工程依過去編法帶入。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core.budget import assumed as a  # noqa: E402
from bridgerepair.core.budget import barrier  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget.contract import Contract, Item  # noqa: E402

BOARDS = tuple(n for n, _e in m.DEFAULT_SAFETY)
FIX = '混凝土剝落(鋼筋裸露)修補'
NAMES = (FIX, '橋面清理費', '鋼筋，植筋', '結構用混凝土，預拌，210kgf/cm2，第1型水泥，含澆置及搗實', a.CONE, a.LAMP, a.FLAG, a.HORSE, a.SIGN, a.LED, a.BLOCK, a.VAN, a.TRUCK6, a.TRUCK10, a.CRANE, a.DIGGER,
         a.BOAT_ITEM, a.RAFT_ITEM, a.TRUCK_ITEM, a.LIFT_ITEM, a.LOW_BED, a.SCAFFOLD_ITEM, a.GUARD, a.PULL, a.CYLINDER, a.MORTAR, *BOARDS)


def project(where, skip=()):
    c = Contract(f'115年度{where}橋梁維修工程', 'X', groups=[['一', '工程']], items=[Item(f'壹.一.{i}', n, '式', 100, '一') for i, n in enumerate(NAMES, 1) if n not in skip])
    return m.Project(contract=c, title=c.title)


def bridge(*rows, **k):
    return m.BridgeBudget(direct=list(rows), days=6, **k)


REPAIR = m.Row(FIX, '20', '1', 'S1主梁')


@pytest.mark.parametrize('where,way,has,lacks', [
    ('北港', '', {a.RAFT_ITEM: 12, a.CRANE: 16, a.LED: 6, a.FLAG: 6, a.VAN: 48, a.MORTAR: 1}, (a.SCAFFOLD_ITEM, a.TRUCK6, a.SIGN, a.PULL)),
    ('北港', '橋檢車', {a.TRUCK_ITEM: 6, a.LOW_BED: 2, a.FLAG: 12}, (a.BOAT_ITEM, a.CRANE)),
    ('斗六', '', {a.SCAFFOLD_ITEM: None, a.TRUCK6: 48, a.SIGN: 2, a.LAMP: 6}, (a.BOAT_ITEM, a.LED)),
    ('斗六', '高空作業車', {a.LIFT_ITEM: 6, a.FLAG: 12, a.VAN: 48}, (a.SCAFFOLD_ITEM, a.LOW_BED, a.CRANE)),
    ('北港', 'CTR膠筏船', {a.RAFT_ITEM: 12, a.CRANE: 16}, (a.BOAT_ITEM,)),
    ('斗六', 'CTR膠筏船', {a.RAFT_ITEM: 6, a.CRANE: 16}, (a.BOAT_ITEM, a.SCAFFOLD_ITEM)),
    ('北港', '高空作業車', {a.LIFT_ITEM: 6, a.FLAG: 12, a.LED: 6}, (a.BOAT_ITEM, a.CRANE)),
    ('斗六', '工作船', {a.BOAT_ITEM: 6, a.CRANE: 48}, (a.SCAFFOLD_ITEM,)),
    ('北港', '工作船', {a.BOAT_ITEM: 6, a.CRANE: 48}, (a.RAFT_ITEM,))])
def test_by_vendor_and_access(where, way, has, lacks):
    got = {r.item: r.qty(6) for r in a.suggest(project(where), bridge(REPAIR, work={'access': way} if way else {}))}
    assert all(got[k] == v for k, v in has.items()) and not set(lacks) & set(got) and not set(BOARDS) & set(got)


def test_barrier_cleaning_and_railing_only():
    for where, has in (('北港', {a.GUARD: 14.6, a.TRUCK6: 8, a.DIGGER: 8}), ('斗六', {a.BLOCK: 14, a.TRUCK10: 8, a.DIGGER: 8})):
        p = project(where)
        got = {r.item: r.qty(6) for r in a.suggest(p, bridge(*barrier.rows(p.contract, 'TYPE-B', barrier.GENERAL, '14.6', no='1', component='S1橋護欄')))}
        assert all(got[k] == v for k, v in has.items()) and got[a.PULL] == 2 and got[a.CYLINDER] == 1
        assert not {a.BOAT_ITEM, a.RAFT_ITEM, a.SCAFFOLD_ITEM, a.MORTAR} & set(got)
    p = project('北港', skip=(a.LED,))
    names = [r.item for r in a.suggest(p, bridge(m.Row('橋面清理費', '1')))]
    assert names == [a.CONE, a.LAMP, a.FLAG, a.HORSE, a.VAN]                # 契約沒有的略過
    assert a.BOAT_ITEM not in [r.item for r in a.suggest(p, bridge(m.Row(FIX, '1', '1', 'S1橋護欄')))]


def test_fill_and_keep_edits():
    p = project('北港')
    bs = [bridge(), bridge(REPAIR), bridge(m.replace(REPAIR)), bridge(REPAIR, assumed=[m.Row(a.FLAG, '1')])]
    assert a.fill(p, bs) == bs[1:3] and not bs[0].assumed and [r.expr for r in bs[3].assumed] == ['1']
    assert a.fill(p, bs) == []
    bs = [m.BridgeBudget.from_dict(b.to_dict()) for b in bs]
    bs[1].work, bs[2].work = {'access': '橋檢車'}, {'access': '橋檢車'}
    bs[2].assumed[0].expr = '30'
    assert a.fill(p, bs) == bs[1:2] and a.TRUCK_ITEM in [r.item for r in bs[1].assumed]
    assert bs[2].assumed[0].expr == '30' and a.RAFT_ITEM in [r.item for r in bs[2].assumed]
    bs[1].assumed = []                                      # 清空後不再自動帶入
    assert a.fill(p, bs) == [] and not bs[1].assumed


def test_own_combination_is_kept():
    p = project('北港')
    p.assumed = [m.Row(a.FLAG, '3*工期'), m.Row(a.CONE, '5')]
    rows = {r.item: r.expr for r in a.suggest(p, bridge(REPAIR))}
    assert rows[a.FLAG] == '3*工期' and rows[a.CONE] == '5' and a.VAN not in rows and a.RAFT_ITEM in rows


def test_panel_access(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    folder = tmp_path / '北港' / '01.甲橋'
    m.save_bridge(folder, bridge(REPAIR))
    make = lambda p: bp.BudgetPanel(p, [bp.BudgetBridge('k', '甲橋', folder)], folder.parent, tmp_path)  # noqa: E731
    panel = make(project('北港'))
    has = lambda n: n in [r.item for r in panel.budget.assumed]  # noqa: E731
    assert has(a.RAFT_ITEM) and panel.access_box.currentText() == 'CTR膠筏船' and '假設工程' in panel.brought_lbl.text() and '依過去編法' in panel.assumed_table.sum_lbl.text()
    panel.access_box.setCurrentText('橋檢車')
    assert has(a.TRUCK_ITEM) and not has(a.RAFT_ITEM) and panel.assumed_table.rowCount() == len(panel.budget.assumed) and panel.save()
    panel = make(m.load_project(folder.parent))
    assert panel.access_box.currentText() == '橋檢車' and not panel.dirty()
    panel.budget.assumed[0].expr = '99'
    panel.access_box.setCurrentText('施工架')
    assert has(a.TRUCK_ITEM) and not has(a.SCAFFOLD_ITEM)
    panel.apply_common()
    assert has(a.SCAFFOLD_ITEM) and panel.budget.assumed[0].expr == '99' and app is not None
