"""v10.30.003：保險費第一次派工編契約全額，之後為 0。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from bridgerepair.core.budget import contract as ct  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget import template as tp  # noqa: E402
from bridgerepair.core.budget import workbooks as wb  # noqa: E402

from .test_v930 import budget, project, write_xml  # noqa: E402, F401


def test_first_and_later(project):  # noqa: F811
    x = next(x for x in project.contract.percents if x.insurance)
    assert (x.no, x.fixed) == ('六', 99)
    for name, want in (('第一次派工', 99), ('第1次派工', 99), ('第 一 次派工', 99), ('第二次派工', 0), ('第十一次派工', 0), ('第11次派工', 0), ('緊急派工', 99)):
        project.dispatch = name
        assert m.compute(project, [budget()]).percents['六'] == want, name
    project.previous = [{'name': '甲', 'amount': 1, 'note': ''}]
    assert m.compute(project, [budget()]).percents['六'] == 0                # 看不出第幾次，但已有歷次派工
    project.dispatch, project.insurance = '第一次派工', 500
    t = m.compute(m.Project.from_dict(project.to_dict()), [budget()])
    base = sum(t.groups.values()) + t.percents['四'] + t.percents['五'] + 500
    assert t.percents['六'] == 500 and t.percents['七'] == ct.round_half(base * .05)         # 營業稅跟著變
    project.use_contract(project.contract)
    assert project.insurance == 0


def test_old_file_without_amount(project):  # noqa: F811
    raw = project.to_dict()
    for x in raw['contract']['percents']:
        del x['fixed']
    p = m.Project.from_dict(raw)
    assert m.compute(p, [budget()]).percents['六'] > 99                      # 不知道金額：依比率，畫面提醒
    p.dispatch = '第二次派工'
    assert m.compute(p, [budget()]).percents['六'] == 0


@pytest.mark.parametrize('name,want', [('第一次派工', 99), ('第二次派工', 0), ('緊急派工', 99)])
def test_excel_and_back(project, tmp_path, name, want):  # noqa: F811
    project.dispatch = name
    path = wb.export_budget(tmp_path / 'b', project, [('甲橋', budget())])
    find = lambda book: next(r for r in book[wb.detail_name(project)].iter_rows(values_only=True) if '保險費' in str(r[1]))  # noqa: E731
    assert find(load_workbook(path, data_only=True))[5] == want
    assert next(x for x in tp.read_template(path).contract.percents if x.insurance).fixed == 99


def test_panel(project, tmp_path):  # noqa: F811
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.budget_panel import BudgetBridge, BudgetPanel
    f = tmp_path / 's' / '01.甲橋'
    m.save_bridge(f, budget())
    raw = project.to_dict()
    raw['contract']['percents'][2].pop('fixed')
    panel = BudgetPanel(m.Project.from_dict(raw), [BudgetBridge('k', '甲橋', f)], f.parent, tmp_path)
    assert '保險費' in panel.warn_lbl.text() and '六' not in panel.rate_spins
    panel.insurance_spin.setValue(1234)
    panel._collect_contract()
    assert panel.project.insurance == 1234 and '保險費' not in panel.warn_lbl.text()
    panel.tabs.setCurrentWidget(panel.total_tab)
    text = lambda: [(panel.total_table.item(r, 1).text(), panel.total_table.item(r, 2).text()) for r in range(panel.total_table.rowCount())]  # noqa: E731
    assert ('保險費（契約金額）', '1,234') in text()
    panel.edits['dispatch'].setText('第二次派工')
    panel._collect_contract()
    assert ('保險費（只編在第一次派工）', '0') in text() and app is not None
    assert panel._use_contract(project.contract, lambda p: p.use_contract(project.contract)) and panel.insurance_spin.value() == 99
