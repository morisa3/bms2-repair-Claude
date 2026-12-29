"""v9.60：預算書板型一次匯入、護欄重作（ST-1）、橋下淨高自動帶入。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from bridgerepair.core import annotations as an  # noqa: E402
from bridgerepair.core.budget import barrier, duration  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget import workbooks as wb  # noqa: E402
from bridgerepair.core.budget.contract import Contract, Item, Percent  # noqa: E402
from bridgerepair.core.budget.template import read_template  # noqa: E402

NAMES = (('鋼筋，SD280W，熱軋，連工帶料', 'KG', 30), ('鋼筋，SD420W，熱軋，連工帶料', 'KG', 31), ('鋼料熱浸鍍鋅', 'kg', 12), ('鋼筋，植筋', '孔', 110),
         ('結構用混凝土，預拌，210kgf/cm2，第1型水泥，含澆置及搗實', 'M3', 2500), ('結構用混凝土，預拌，210kgf/cm2，第2型水泥，含澆置及搗實', 'M3', 2600),
         ('結構用混凝土，預拌，280kgf/cm2，第1型水泥，含澆置及搗實', 'M3', 2700), ('結構用混凝土，預拌，280kgf/cm2，第2型水泥，含澆置及搗實', 'M3', 2800),
         ('普通模板，一般工程用', 'M2', 600), ('鋼製模板，RC護欄用', 'M2', 700), ('金屬橋欄杆，鋼管(單管)', 'M', 3000), ('不銹鋼鈑排水孔及安裝(15*30*50CM,T=2MM)', '處', 2000))


@pytest.fixture
def contract():
    items = [Item(f'壹.一.{i}', n, u, p, '一') for i, (n, u, p) in enumerate(NAMES, 1)] + [Item('壹.二.1', '旗手', '工', 1000, '二')]
    return Contract('115年度斗六橋梁維修工程', 'X1', groups=[['一', '橋梁維修工程'], ['二', '材料設備檢驗費']], items=items,
                    percents=[Percent('三', '品質管理費(約為壹.一~壹.二之2%)', 2.0, ['一', '二']), Percent('四', '營業稅(為壹.一~壹.三之5%)', 5.0, ['一', '二', '三'])])


@pytest.mark.parametrize('kind,env,want', [
    ('TYPE-A', '一般環境', [('植筋', 100), ('SD280W', 284.9), ('210kgf/cm2，第1型', 2.43), ('鋼製模板', 18.5)]),
    ('TYPE-A', '海洋鹽害環境', [('植筋', 100), ('SD280W', 284.9), ('鍍鋅', 284.9), ('280kgf/cm2，第2型', 2.43), ('鋼製模板', 18.5)]),
    ('TYPE-B', '一般環境', [('植筋', 100), ('SD280W', 255.6), ('210kgf/cm2，第1型', 2.4), ('普通模板', 18.7)]),
    ('TYPE-B', '海洋鹽害環境', [('植筋', 100), ('SD280W', 255.6), ('鍍鋅', 255.6), ('280kgf/cm2，第2型', 2.4), ('普通模板', 18.7)])])
def test_barrier_table_per_metre(contract, kind, env, want):
    rows = barrier.rows(contract, kind, env, '10', no='1', component='橋護欄')
    head = rows.pop(0)
    assert (head.item, head.expr, head.unit, head.no, head.drawing, head.component) == (f'紐澤西式護欄({kind})施作', '10', 'M', '1', 'ST-1', '橋護欄')
    assert len(rows) == len(want) and all(n in r.item and r.qty(0) == q for r, (n, q) in zip(rows, want))
    assert not any(r.no or r.drawing or r.unit for r in rows) and all(contract.find(r.item) for r in rows)


def test_barrier_length_expression_drain_and_missing_item(contract):
    rows = barrier.rows(contract, 'TYPE-A', barrier.GENERAL, '7.2*2', drain=True)
    assert rows[1].expr == '10*(7.2*2)' and rows[1].qty(0) == 144 and rows[-1].qty(0) == 4
    assert barrier.rows(Contract(), 'TYPE-B', barrier.GENERAL, 5)[1].item == '16φ鋼筋植筋'


def test_annotation_expands_barrier_and_estimates_length(contract):
    a = lambda i, method, unit: an.DefectAnnotation(id=i, view='plan', x=0, y=0, target_no=f'No.{i}', width=.5, height=14.4, repair_type=an.REPAIR_TYPE_OTHER, method=method, unit=unit)  # noqa: E731
    rows = m.rows_from_annotations([a('1', '紐澤西式護欄(TYPE-B)重作，詳圖ST-1', 'm'), a('2', '紐澤西護欄重作+金屬橋欄杆，鋼管(單管)加高', 'm'), a('3', '金屬橋欄杆，鋼管(單管)加高', 'm')],
                                   contract, barrier.MARINE)
    assert [r.no for r in rows if r.no] == ['1', '2', '3'] and len(rows) == 6 + 7 + 1
    assert rows[2].expr == '25.56*14.4' and rows[8].expr == '28.49*14.4' and '單管' in rows[12].item and rows[12].expr == '14.4'
    assert duration.work_of(m.BridgeBudget(direct=rows, work={'barrier': 3}), '北港').barrier == pytest.approx(43.2)
    assert [barrier.kind_of(t) for t in ('既有護欄整修，改建成紐澤西護欄(TYPE-A)', '紐澤西護欄，活動式', '金屬護欄損傷修復(更換)', '橋面、橋台、護欄洩水孔泥沙清理')] == ['TYPE-A', '', '', '']


def test_template_round_trip(contract, tmp_path):
    p = m.Project(contract=contract, title='115年度斗六橋梁維修工程', dispatch='第二次派工', place='斗六市', limit=1000, limit_times=2, previous=[{'name': '第一次派工', 'amount': 300, 'note': '甲橋'}],
                  self_rates={**m.SELF_RATES, 'design_over': 7.5})
    path = wb.export_budget(tmp_path / 'a', p, [('甲橋', m.BridgeBudget(direct=[m.Row('旗手', '2')]))], None, 1)
    t = read_template(path)
    assert [(i.no, i.name, i.unit, i.price, i.group) for i in t.contract.items] == [(i.no, i.name, i.unit, i.price, i.group) for i in contract.items]
    assert t.contract.percents == contract.percents and t.contract.groups == contract.groups
    q = m.Project(note='自訂')
    t.apply(q)
    assert (q.title, q.dispatch, q.place, q.limit, q.limit_times, q.previous, q.self_rates, q.note) == (p.title, p.dispatch, p.place, 1000, 2, p.previous, m.SELF_RATES, '自訂')
    assert m.compute(q, [m.BridgeBudget(direct=[m.Row('旗手', '2')])]) == m.compute(p, [m.BridgeBudget(direct=[m.Row('旗手', '2')])])
    book = load_workbook(path)
    book['第二次派工金額']['E10'] = '=1+1'
    book.save(tmp_path / 'b.xlsx')
    (tmp_path / 'c.xlsx').write_bytes(b'x')
    for bad in (tmp_path / 'b.xlsx', tmp_path / 'c.xlsx', wb.export_lists(tmp_path / 'l', p, [], 1)):
        with pytest.raises(ValueError):
            read_template(bad)


def test_clearance_text():
    assert [m.clearance_text(v) for v in ('2.45', 'P01=6.50\nP02=11.40', '無', None, 'A1=2.1', 3.0)] == ['2.45', 'P1:6.50m/P2:11.40m', '', '', '2.1', '3.0']


def test_panel(contract, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    fs = [tmp_path / '北港' / n for n in ('01.甲橋', '02.乙橋', '03.丙橋')]
    m.save_bridge(fs[0], m.BridgeBudget(direct=[m.Row('旗手', '1')]))
    m.save_bridge(fs[2], m.BridgeBudget(clearance='9', clearance_from='2', direct=[m.Row('旗手', '1')]))
    bridges = [bp.BudgetBridge(f.name, f.name[3:], f, '', '2.45') for f in fs]
    panel = bp.BudgetPanel(m.Project(), bridges, fs[0].parent, tmp_path)
    assert [b.clearance for b in panel.budgets.values()] == ['2.45', '2.45', '9'] and panel.dirty() and panel.save()
    assert m.load_bridge(fs[0]).clearance == '2.45' and not (fs[1] / '01.brigdeFEdata').exists()
    again = bp.BudgetPanel(m.Project(), [bp.BudgetBridge(fs[0].name, '甲橋', fs[0], '', '3')], fs[0].parent, tmp_path)
    assert again.budget.clearance == '3'                        # 基本資料更新後跟著變
    again.clear_edit.setText('5')
    again.clear_edit.editingFinished.emit()
    assert again.budget.clearance == '5'
    again.clear_edit.clear()
    again.clear_edit.editingFinished.emit()
    assert again.budget.clearance == again.clear_edit.text() == '3'

    path, asked = wb.export_budget(tmp_path / 'a', m.Project(contract=contract, title=contract.title, limit=1000), []), []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Yes)
    assert panel.load_template(path) and panel.project.limit == 1000 and len(panel.project.contract.items) == 13
    assert '工程不同' in asked[0] and '保留目前設定' in asked[0]
    monkeypatch.setattr(bp.BarrierDialog, 'exec', lambda self: self.length.setText('10') or 1)
    panel.add_barrier()
    assert panel.budget.direct[-4].expr == '10*10' and panel.budget.direct[-5].component == '橋護欄'
    assert app is not None
