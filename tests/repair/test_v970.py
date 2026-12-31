"""v9.70：圖面標註直接帶入維修工項、構件編號換算成名稱。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core import annotations as an  # noqa: E402
import dataclasses
from bridgerepair.core.budget import components as cp  # noqa: E402
from bridgerepair.core.budget import duration  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget.contract import Contract, Item  # noqa: E402

FIX = '混凝土剝落(鋼筋裸露)修補'


@pytest.fixture
def contract():
    return Contract('115年度斗六橋梁維修工程', 'X', groups=[['一', '橋梁維修工程']],
                    items=[Item('壹.一.1', FIX, 'M2', 1000, '一'), Item('壹.一.2', '橋面、橋台、護欄洩水孔泥沙及伸縮縫清理費', '座', 5000, '一')])


def ann(i, no, code='', **k):
    return an.DefectAnnotation(**{'id': str(i), 'x': 0, 'y': 0, 'width': 2, 'height': 1.5, 'target_no': no, 'component_code': code, **k})


@pytest.mark.parametrize('codes,want', [
    (['2S1-1', '1G8', '1D2-1'], 'S1主梁、S1橫隔梁、S2橋面板'), (['1G1', '2G3', '1G4'], 'S1、S2主梁'), (['4G1', '2G1', '3G1', '1D2'], 'S2~S4主梁、S1橫隔梁'),
    (['1D1', '3D1', '2S1'], 'S1橫隔梁、S3橫隔梁、S2橋面板'), (['S1-L', '1S1'], 'S1橋面板'), (['S2-R護欄', 'S1橋面'], 'S1橋面、S2橋護欄'), (['A1橋台', 'P1墩柱-2', 'P1帽梁'], 'A1橋台、P1墩柱、P1帽梁'), (['樓梯底板'], '樓梯底板')])
def test_component_names(codes, want):
    assert cp.label([p for i, c in enumerate(codes) for p in cp.places(ann(i, '1', c))]) == want


def test_custom_location_culvert_pier_and_cleaning():
    one = lambda **k: cp.label(cp.places(ann(1, '1', '1S1-1', **k)))  # noqa: E731
    assert one(location_text='2G1-8.5~11.5、15~15.5、\n2G2-4L~6L') == 'S2主梁' and one(location_text='A1橋台\n左側') == 'A1橋台左側'
    assert one(output_group='底板') == 'S1底板' and one(repair_type=an.REPAIR_TYPE_CLEAN) == '橋梁路面'
    assert cp.label(cp.places(ann(1, '1', view=an.VIEW_PIER, span_index=2))) == 'P2橋墩' and cp.label(cp.places(ann(1, '1'))) == ''


def test_rows(contract):
    rows = m.rows_from_annotations([ann(1, 'No.10', '1G1'), ann(2, 'No.2', '2S1-1'), ann(3, 'No.2', '1G8'), ann(4, 'No.2', '1D2'), ann(5, 'No.3', '1G1'),
                                    ann(6, 'No.3', '1G1', method='特殊工法，詳圖ST-3'), ann(7, 'No.4', repair_type=an.REPAIR_TYPE_CLEAN)], contract)
    assert [(r.no, r.component, r.deterioration, r.item, r.drawing, r.expr) for r in rows] == [
        ('2、3、10', 'S1主梁、S1橫隔梁、S2橋面板', '混凝土剝落鋼筋外露', FIX, 'ST-9a', '2*1.5*5'), ('3', 'S1主梁', '混凝土剝落鋼筋外露', '特殊工法', 'ST-3', '2*1.5'),
        ('4', '橋梁路面', '橋面與伸縮縫積土、兩側排水孔阻塞', '橋面、橋台、護欄洩水孔泥沙及伸縮縫清理費', '', '1')]


def test_merged_quantity_matches_drawing_total(contract):
    from bridgerepair.core.qty_table import build_repair_qty_rows
    import random
    rnd = random.Random(1)
    for n in range(1, 60):
        anns = [ann(i, f'No.{i}', '1G1', width=round(rnd.uniform(.1, 2), 2), height=round(rnd.uniform(.1, 2), 2), wrap_left_m=rnd.choice((0, 0, .35)), depth_m=.05) for i in range(1, n + 1)]
        [row] = m.rows_from_annotations(anns, contract)
        assert row.qty(0) == build_repair_qty_rows(anns)[0].qty
        solid = [dataclasses.replace(a, unit='m3') for a in anns]
        [row] = m.rows_from_annotations(solid, Contract())
        assert row.qty(0) == build_repair_qty_rows(solid)[0].qty
    [row] = m.rows_from_annotations([ann(i, f'{i}', '1G1', width=.35, height=.35) for i in (1, 2)], contract)
    assert row.qty(0) == .24 and row.expr == '0.12*2'                   # 圖面每處 0.12，不寫成 0.35*0.35*2＝0.25


def test_list_sheet_row_height(contract, tmp_path):
    from openpyxl import load_workbook
    from bridgerepair.core.budget import workbooks as wb
    b = m.BridgeBudget(direct=[m.Row(FIX, '1', '1~4、6~8', 'S1主梁、S1橫隔梁、S3橫隔梁、S2橋面板、S3橋面板、S1橋護欄'), m.Row(FIX, '1', '9', 'S1主梁')])
    path = wb.export_lists(tmp_path / 'l', m.Project(contract=contract), [('甲橋', b)])
    ws = next(s for s in load_workbook(path) if s['A2'].value == '橋名：甲橋')
    assert ws.row_dimensions[5].height > 49 and ws.row_dimensions[6].height is None and wb.read_lists(path)['甲橋'].direct == b.direct


def test_barrier_wording(contract):
    from bridgerepair.core.budget import barrier
    assert [barrier.kind_of(t) for t in ('紐澤西式護欄(Tpye-B)施作，詳圖ST-1', '紐澤西式護欄(Type-A)施作', '紐澤西護欄 B型 新作', '活動式紐澤西護欄施作', '護欄(Type-B)修補')] == ['TYPE-B', 'TYPE-A', 'TYPE-B', '', '']
    a = [ann(i, 'No.2', 'S1-L護欄', width=.3, height=28, repair_type=an.REPAIR_TYPE_OTHER, method='紐澤西式護欄(Tpye-B)施作，詳圖ST-1') for i in (1, 2)]
    rows = m.rows_from_annotations(a, contract, barrier.MARINE)
    assert len(rows) == 6 and rows[2].expr == '25.56*(28*2)' and rows[2].qty(0) == 1431.36
    assert (rows[0].item, rows[0].qty(0), rows[0].unit, rows[0].drawing) == ('紐澤西式護欄(Type-B)施作', 56, 'M', 'ST-1')


def test_heading_row(contract, tmp_path):
    from openpyxl import load_workbook
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.core.budget import drawing
    from bridgerepair.core.budget import workbooks as wb
    from bridgerepair.ui.budget_tables import DIRECT_COLS, RowTable
    p, head = m.Project(contract=contract), m.Row('紐澤西式護欄(Type-B)施作', '28*2', '1', 'S1橋護欄', '高度不足', 'ST-1', 'M')
    b = m.BridgeBudget(direct=[head, m.Row(FIX, '2')])
    assert m.bridge_issues(b, contract) == [] and m.bridge_totals(b, contract) == (2000, 0) and [r.item for r in b.rows()] == [FIX]
    assert m.BridgeBudget.from_dict(b.to_dict()).direct == b.direct
    line = drawing.list_table('甲橋', b, p).lines[1].cells
    assert line[5:] == ['M', '56.0', '', '', '']
    path = wb.export_lists(tmp_path / 'l', p, [('甲橋', b)])
    ws = next(s for s in load_workbook(path) if s['A2'].value == '橋名：甲橋')
    assert [ws[f'{c}5'].value for c in 'DFGHIJ'] == ['紐澤西式護欄(Type-B)施作', 'M', '=ROUND(28*2,2)', None, None, None] and wb.read_lists(path)['甲橋'].direct == b.direct

    t = RowTable(DIRECT_COLS)
    t.load(b.direct, 0, contract)
    show = lambda r: [t.item(r, t.keys.index(k)).text() for k in ('qty', 'unit', 'price', 'amount', 'item_no')]  # noqa: E731
    assert show(0) == ['56.00', 'M', '', '', ''] and 'M2' == show(1)[1]
    t.setCurrentCell(0, 0)
    t.add_item(FIX)                                         # 標題列不被取代，工項插在下方
    assert b.direct[0] is head and b.direct[1].item == FIX and len(b.direct) == 3
    t.item(1, t.keys.index('item')).setText('自訂工法')
    assert m.bridge_issues(b, contract)
    t.item(1, t.keys.index('unit')).setText('處')
    t.item(1, t.keys.index('expr')).setText('1')
    assert b.direct[1].unit == '處' and not m.bridge_issues(b, contract)
    t.item(1, t.keys.index('item')).setText(FIX)
    assert b.direct[1].unit == '' and show(1)[1] == 'M2' and app is not None


def test_units_numbers_and_railing(contract):
    rows = m.rows_from_annotations([ann(1, '1', '1G1'), ann(2, '2', '1G1', unit='m3', depth_m=.1)], contract)
    assert [(r.no, r.expr) for r in rows] == [('1', '2*1.5'), ('2', '')]          # 單位不同：分列，不默默少算
    assert m._no_text(['3', '1', '2', '5', '7', '8', 'x']) == '1~3、5、7、8、x'
    work = lambda c: duration.work_of(m.BridgeBudget(direct=[m.Row(FIX, '5', '1', c), m.Row(FIX, '2', '2', 'S1主梁')]), '北港')  # noqa: E731
    assert (work('S1、S2橋護欄').railing, work('S1主梁、S1橋護欄').railing) == (5, 0)


def test_sync(contract):
    one, two = (m.rows_from_annotations([ann(i, f'{i}', '1G1') for i in range(1, n)], contract) for n in (2, 3))
    b = m.BridgeBudget()
    assert m.sync_drawn(b, []) == '' and m.sync_drawn(b, one) == 'filled' and b.direct == one and m.sync_drawn(b, one) == ''
    b = m.BridgeBudget.from_dict(b.to_dict())
    assert m.sync_drawn(b, two) == 'filled' and b.direct[0].no == '1、2' and m.sync_drawn(b, []) == ''
    b.direct[0].expr = '9'                                  # 自己改過：不覆蓋
    assert b.drawn[0].expr == '2*1.5*2' and m.sync_drawn(b, two) == '' and m.sync_drawn(b, one) == 'stale' and b.direct[0].expr == '9'
    b.direct = []                                           # 帶入後清空：不再自動帶入
    assert m.sync_drawn(b, one) == 'stale' and not b.direct
    old = m.BridgeBudget(direct=[m.Row(FIX, '1')])
    assert m.sync_drawn(old, one) == '' and old.direct[0].expr == '1'


def test_panel(contract, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    fs = [tmp_path / '斗六' / n for n in ('01.甲橋', '02.乙橋', '03.丙橋')]
    for f in fs[:2]:
        (f / '01.brigdeFEdata').mkdir(parents=True)
        an.save_annotations(f, [ann(1, 'No.1', '1G8')])
    m.save_bridge(fs[1], m.BridgeBudget(direct=[m.Row(FIX, '7')]))
    bridges = [bp.BudgetBridge(f.name, f.name[3:], f) for f in fs]
    make = lambda p: bp.BudgetPanel(p, bridges, fs[0].parent, tmp_path, current='01.甲橋')  # noqa: E731
    panel = make(m.Project(checked=[]))
    assert panel.budget.empty and panel.brought_lbl.isHidden()          # 還沒有契約：先不帶入
    assert panel._use_contract(contract, lambda p: p.use_contract(contract))
    assert [(r.component, r.expr) for r in panel.budget.direct] == [('S1主梁', '2*1.5')] and panel.budgets['02.乙橋'].direct[0].expr == '7'
    assert panel.project.checked == ['01.甲橋'] and '甲橋' in panel.brought_lbl.text() and '隨圖面更新' in panel.direct_table.sum_lbl.text() and panel.save()

    an.save_annotations(fs[0], [ann(1, 'No.1', '1G8'), ann(2, 'No.2', '1D1', method='特殊工法')])
    panel = make(m.load_project(fs[0].parent))
    assert len(panel.budget.direct) == 2 and panel.save()
    panel.direct_table.setCurrentCell(1, 0)
    panel.direct_table.add_item(FIX)                                    # 不在契約內的工法直接換成選的工項
    assert len(panel.budget.direct) == 2 and panel.budget.direct[1].item == FIX and panel.save()
    an.save_annotations(fs[0], [ann(1, 'No.1', '2S1-1')])
    panel = make(m.load_project(fs[0].parent))
    assert len(panel.budget.direct) == 2 and '沒有自動更新' in panel.direct_table.note_lbl.text()

    pick = []
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: 0)
    monkeypatch.setattr(QMessageBox, 'clickedButton', lambda self: next((b for b in self.buttons() if b.text() == pick[-1]), None))
    for text, n in (('取消', 2), ('加到最後', 3), ('取代', 1)):
        pick.append(text)
        panel.bring_annotations()
        assert len(panel.budget.direct) == n
    assert panel.budget.direct[0].component == 'S2橋面板' and '隨圖面更新' in panel.direct_table.sum_lbl.text()
    assert app is not None
