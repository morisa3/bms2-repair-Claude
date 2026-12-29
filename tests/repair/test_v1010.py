"""v10.10：告示牌等安衛器材獨立成一個項目；預算書編制可拆到副螢幕。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from openpyxl import load_workbook  # noqa: E402

from bridgerepair.core.budget import assumed as a  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget import workbooks as wb  # noqa: E402
from test_v1000 import BOARDS, REPAIR, bridge, project  # noqa: E402


def test_filled_once_per_dispatch():
    p = project('北港')
    assert a.fill(p, [m.BridgeBudget()]) == [] and not p.safety.rows()              # 還沒有任何工項時不帶入
    bs = [bridge(REPAIR), bridge(m.replace(REPAIR))]
    a.fill(p, bs)
    assert [(r.item, r.expr) for r in p.safety.assumed] == list(m.DEFAULT_SAFETY) and p.safety_title == '第一次派工職業安全衛生器材'
    assert not set(BOARDS) & {r.item for b in bs for r in b.assumed}
    assert m.compute(p, bs).qty[p.contract.find(BOARDS[3]).no] == 1 and m.compute(p, []).qty[p.contract.find(BOARDS[0]).no] == 6
    p.safety.assumed[0].expr = '8'
    p.dispatch = '第二次派工'
    q = m.Project.from_dict(p.to_dict())
    a.fill(q, bs)
    assert q.safety.assumed[0].expr == '8' and q.safety == p.safety
    q.safety.assumed = []
    a.fill(q, bs)
    assert not q.safety.assumed                                                     # 清空後不再自動帶入


def test_v1000_project_upgrades():
    """v10.00 把告示牌帶在第一座橋：沒改過的自動移走，存過的常用組合也不再含告示牌。"""
    p, b = project('北港'), bridge(REPAIR)
    old = a.suggest(p, b) + [m.Row(BOARDS[3], '1')]
    b.assumed, b.guessed = [m.replace(r) for r in old], old
    raw = p.to_dict()
    raw['assumed'].append({'item': BOARDS[3], 'expr': '1'})
    del raw['safety']
    p = m.Project.from_dict(raw)
    assert p.assumed == m.Project().assumed
    a.fill(p, [b])
    assert BOARDS[3] not in [r.item for r in b.assumed] and len(p.safety.assumed) == 5


def test_workbooks(tmp_path):
    p, bs = project('北港'), [bridge(REPAIR), bridge(m.replace(REPAIR))]
    p.limit = 1000000
    a.fill(p, bs)
    rows = [('甲橋', bs[0]), ('乙橋', bs[1])]
    path = wb.export_budget(tmp_path / 'b', p, rows)
    book = load_workbook(path, data_only=True)
    ws = book[wb.S_CALC]
    heads = [(r, ws.cell(r, 1).value) for r in range(4, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)]
    assert [t for _r, t in heads] == ['一、甲橋', '二、乙橋', '第一次派工職業安全衛生器材']
    at = heads[-1][0]
    assert [(ws.cell(at + i, 1).value, ws.cell(at + i, 2).value, ws.cell(at + i, 5).value) for i in range(1, 6)] == [(i, n, float(e)) for i, (n, e) in enumerate(m.DEFAULT_SAFETY, 1)]
    stat = book[wb.S_STAT]
    assert next(r[4].value for r in stat.iter_rows() if r[1].value == BOARDS[0]) == 6
    lists = wb.export_lists(tmp_path / 'l', p, rows)
    book = load_workbook(lists, data_only=True)
    cost = [[c.value for c in r] for r in book[wb.S_COST].iter_rows(min_row=3)]
    assert cost[2][:2] == [None, p.safety_title] and cost[3][5] == sum(sum(m.bridge_totals(b, p.contract)) for b in (*bs, p.safety))
    back = wb.read_lists(lists)
    assert list(back) == ['甲橋', '乙橋', p.safety_title] and [(r.item, r.expr) for r in back[p.safety_title].assumed] == list(m.DEFAULT_SAFETY)


def test_panel_page(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    folder = tmp_path / '北港' / '01.甲橋'
    m.save_bridge(folder, bridge(REPAIR, assumed=[m.Row(a.FLAG, '1'), m.Row(BOARDS[3], '1')]))
    panel = bp.BudgetPanel(project('北港'), [bp.BudgetBridge('k', '甲橋', folder)], folder.parent, tmp_path)
    assert [panel.tabs.tabText(i) for i in (2, 3)] == ['③ 職業安全衛生器材', '④ 派工金額'] and panel.safety_table.rowCount() == 5
    assert '重複計價' in panel.warn_lbl.text() and not panel.dedupe_btn.isHidden()
    panel.remove_repeated()
    assert [r.item for r in panel.budget.assumed] == [a.FLAG] and panel.assumed_table.rowCount() == 1 and '重複計價' not in panel.warn_lbl.text() and panel.dedupe_btn.isHidden()
    panel.safety_table.item(0, 1).setText('10')
    panel.safety_search.edit.setText('旗手')
    panel.safety_search.table.cellDoubleClicked.emit(0, 0)
    assert panel.project.safety.assumed[-1].item == a.FLAG and '③' in panel.warn_lbl.text()       # 數量還沒填
    assert panel.save() and m.load_project(folder.parent).safety.assumed[0].expr == '10'
    panel.safety_table.clear_rows()
    panel.add_safety()
    assert len(panel.project.safety.assumed) == 5
    new = m.BridgeBudget(assumed=[m.Row(BOARDS[0], '3')])
    monkeypatch.setattr(bp.workbooks, 'read_lists', lambda _p: {'第一次派工職業安全衛生器材': new})
    monkeypatch.setattr(bp.QMessageBox, 'exec', lambda _s: 0)
    monkeypatch.setattr(bp.QMessageBox, 'clickedButton', lambda s: s.buttons()[0])
    assert panel.read_lists('x') and panel.safety_table.rowCount() == 1 and app is not None
