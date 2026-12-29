"""9.30 預算書編制：契約 XML、工項計算、Excel、圖說維修一覽表與操作視窗（契約內容為測試用虛構資料）。"""
import os
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from openpyxl import load_workbook

from bridgerepair.core import annotations as an, dxf_status, folders
from bridgerepair.core.budget import contract as ct, drawing, model as m, workbooks as wb, xlsx_tools as xt

NS = 'http://pcstd.pcc.gov.tw/2003/eTender'
GROUPS = (('一', '橋梁維修工程', (('混凝土剝落(鋼筋裸露)修補', 'M2', '1000.5'), ('橋面、護欄洩水孔清理費', '座', '2000'), ('鋼筋，SD280W', 'KG', '31'), ('小型貨車，總重3~3.9t，租用', '時', '479.4'))),
          ('二', '交通維持設施及管理維護費', (('旗手', '工', '1400'), ('排水孔(15*30*50CM)', '組', '10'))), ('三', '材料設備檢驗費', (('水泥墁料方塊試驗法', '組', '600'),)))


def _pay(no, key, kind, name, unit='', price='0', body='', pct='0'):
    return (f'<PayItem itemKey="{key}" itemNo="{no}" refItemCode="X" itemKind="{kind}"><Description language="zh-TW">{name}</Description><Unit language="zh-TW">{unit}</Unit>'
            f'<Quantity>1</Quantity><Price>{price}</Price><Amount>{price}</Amount><Percent>{pct}</Percent>{body}</PayItem>')


def write_xml(path, price_add=0):
    keys, body = {'一': '3', '二': '4', '三': '5', '四': '6', '五': '7'}, ''
    for no, name, items in GROUPS:
        body += _pay(no, keys[no], 'mainItem', name, body=''.join(_pay(i, 100 + i, 'analysis', n, u, str(float(p) + price_add)) for i, (n, u, p) in enumerate(items, 1)))
    math = lambda *refs: '<math xmlns="http://www.w3.org/1998/Math/MathML"><ci>Amount</ci>' + ''.join(f'<ci>{keys[r]}</ci>' for r in refs) + '<ci>Percent</ci></math>'  # noqa: E731
    body += _pay('四', '6', 'formula', '工程品質管理費(約為壹.一~壹.二之2%)', body=math('一', '二'), pct='2')
    body += _pay('五', '7', 'formula', '包商利潤雜項及管理費(為壹.一~壹.四之7%)', body=math('一', '二', '三', '四'), pct='7')
    body += _pay('六', '8', 'general', '保險費(約為壹.一~壹.四之1%)', '式', '99')
    body += _pay('七', '9', 'formula', '營業稅(為壹.一~壹.六之5%)', body=math('一', '二', '三', '四', '五').replace('<ci>Percent', '<ci>8</ci><ci>Percent'), pct='5')
    path.write_text(f'<?xml version="1.0" encoding="utf-8"?><ETenderSheet xmlns="{NS}"><TenderInformation contractNo="T1"><ContractTitle language="zh-TW">測試橋梁維修工程</ContractTitle>'
                    f'</TenderInformation><DetailList>{_pay("壹", "1", "mainItem", "發包工作費", price="500000", body=body)}</DetailList></ETenderSheet>', encoding='utf-8')
    return path


@pytest.fixture
def project(tmp_path):
    p = m.Project()
    p.use_contract(ct.read_contract(write_xml(tmp_path / 'c.xml')))
    return p


def budget():
    return m.BridgeBudget('東勢鄉', '2.05', 4, direct=[m.Row('混凝土剝落(鋼筋裸露)修補', '0.35*3+1.234', '1', 'S1橋面板', '剝落', 'ST-9a'), m.Row('橋面、護欄洩水孔清理費', '1'),
                                                  m.Row('不在契約', '2', '2', '護欄')], assumed=[m.Row('旗手', '工期'), m.Row('小型貨車，總重3~3.9t，租用', '8*工期')])


def test_contract(project, tmp_path):
    c = project.contract
    assert (c.title, c.number, c.total, len(c.items)) == ('測試橋梁維修工程', 'T1', 500000, 7)
    assert c.find('小型貨車，總重3～3.9t，租用').no == '壹.一.4' and c.items[0].price == 1001 and c.test_group == '三'
    assert [(p.no, p.rate, ''.join(p.scope)) for p in c.percents] == [('四', 2, '一二'), ('五', 7, '一二三四'), ('六', 1, '一二三四'), ('七', 5, '一二三四五六')]
    assert ct.Contract.from_dict(c.to_dict()) == c
    for text in ('<a/>', 'not xml', '<!DOCTYPE x [<!ENTITY a "b">]><ETenderSheet/>'):
        (tmp_path / 'bad.xml').write_text(text, encoding='utf-8')
        with pytest.raises(ValueError):
            ct.read_contract(tmp_path / 'bad.xml')


def test_expressions():
    assert m.evaluate('0.4*(4+1)') == 2 and m.evaluate('８×工期', 16) == 128 and m.evaluate('=3/2') == 1.5
    assert all(m.evaluate(t) is None for t in ('', '2**9', 'abs(1)', '1/0', '(1', '1;2', '__import__("os")'))
    assert ct.round_half(1.005, 2) == 1.01 and ct.round_half(2.5) == 3 and xt.chinese_amount(27330000) == '貳仟柒佰參拾參萬元整' and xt.chinese_amount(100010) == '壹拾萬零壹拾元整'


def test_compute(project):
    b = budget()
    t = m.compute(project, [b, b])
    assert t.qty == {'壹.一.1': 4.6, '壹.一.2': 2, '壹.二.1': 8, '壹.一.4': 64}              # 2.28×2＝4.56 → 1 位小數
    one, two = round(4.6 * 1001) + 4000 + 64 * 479, 11200
    assert t.groups == {'一': one, '二': two, '三': 0} and t.percents['四'] == ct.round_half((one + two) * .02)
    assert t.contract_work == sum(t.groups.values()) + sum(t.percents.values()) and t.build == one + two + t.percents['四']
    assert m.bridge_totals(b, project.contract) == (2282 + 2000, 5600 + 32 * 479)
    assert m.bridge_issues(b, project.contract) == ['維修工項第 3 列「不在契約」不在契約工項內，不計價']


def test_self_costs_step_over_five_million(project):
    b = m.BridgeBudget(direct=[m.Row('橋面、護欄洩水孔清理費', '5000')])
    t = m.compute(project, [b])
    assert t.build == 10_200_000 and t.selfs['manage'] == 150_000 + 78_000


def _formula_cells(path):
    f, v = load_workbook(path, keep_vba=path.suffix == '.xlsm'), load_workbook(path, data_only=True)
    return {(ws.title, c.coordinate): (c.value, v[ws.title][c.coordinate].value) for ws in f for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith('=')}


def test_budget_workbook(project, tmp_path):
    t = m.compute(project, [budget()])
    path = wb.export_budget(tmp_path / 'b.xlsx', project, [('甲橋', budget())])
    book, cells = load_workbook(path, data_only=True), _formula_cells(path)
    assert book.sheetnames == ['總派工額', '第一次派工金額', '數量統計', '數量計算']
    detail = book['第一次派工金額']
    rows = {detail[f'B{r}'].value: r for r in range(8, detail.max_row + 1)}
    assert detail[f'F{rows["發包工作費，合計"]}'].value == t.contract_work and not [r for r in detail.iter_rows(values_only=True) if r[0] == '貳' or '總價' in str(r[1])]
    assert detail[f'D{rows["旗手"]}'].value == 4 and cells['第一次派工金額', f'D{rows["旗手"]}'][0].startswith('=數量統計!E')
    assert [book['數量統計'][f'B{r}'].value for r in (6, 11)] == ['混凝土剝落(鋼筋裸露)修補', '旗手']      # 統計列與明細的公式對得上
    stat = {book['數量統計'][f'B{r}'].value: r for r in range(5, 20)}
    assert cells['第一次派工金額', f'D{rows["旗手"]}'][0] == f'=數量統計!E{stat["旗手"]}'
    assert cells['數量計算', 'E5'][0] == '=ROUND(0.35*3+1.234,2)' and not any('daan' in f for f, _v in cells.values())


def test_limit_is_not_the_award_amount(project, tmp_path):
    assert project.limit == 0 and project.limit_times == 1                  # 匯入契約不會把得標金額當上限
    blank = load_workbook(wb.export_budget(tmp_path / 'n', project, [('甲橋', budget())]), data_only=True)['總派工額']
    assert blank['B9'].value is None and not blank['B13'].value
    project.limit = 1_000_000
    ws = load_workbook(wb.export_budget(tmp_path / 'one', project, [('甲橋', budget())]))['總派工額']
    assert ws['B9'].value == 1_000_000 and not ws['C9'].value              # 還沒擴充：不乘倍數
    project.limit_times, project.previous = 2, [{'name': '第一次派工', 'amount': 300_000, 'note': ''}]
    path = wb.export_budget(tmp_path / 'b', project, [('甲橋', budget())])
    ws, work = load_workbook(path, data_only=True)['總派工額'], m.compute(project, [budget()]).contract_work
    assert load_workbook(path)['總派工額']['B9'].value == '=1000000*2' and ws['B9'].value == 2_000_000 and ws['B14'].value == 1_700_000 - work
    assert ws['A6'].value == '契約金額：貳佰萬元整'
    raw = project.to_dict()
    assert m.Project.from_dict(raw).cap == 2_000_000
    del raw['limit_times']                                                  # 9.30 的存檔
    assert m.Project.from_dict(raw).cap == 1_000_000 and m.Project.from_dict({**raw, 'limit': 500_000}).limit == 0


def test_column_widths_use_the_same_base_font_as_the_old_books(project, tmp_path):
    for path, name in ((wb.export_budget(tmp_path / 'b', project, [('甲橋', budget())]), 'Arial'), (wb.export_lists(tmp_path / 'l', project, [('甲橋', budget())]), '新細明體')):
        with zipfile.ZipFile(path) as z:
            styles = z.read('xl/styles.xml').decode()
        first = load_workbook(path)._fonts[0]
        assert (first.name, first.sz) == (name, 12) and 'Calibri' not in styles


def test_macro_workbook(project, tmp_path):
    vba, vml = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1fake', '計算表自動分頁 統計表自動分頁 DeleteLine'
    old = tmp_path / 'old.xlsm'
    with zipfile.ZipFile(old, 'w') as z:
        z.writestr('xl/vbaProject.bin', vba)
        z.writestr('xl/drawings/vmlDrawing1.vml', vml)
    assert xt.read_macros(old) == vba
    with zipfile.ZipFile(tmp_path / 'no.xlsm', 'w') as z:
        z.writestr('a', 'b')
    with pytest.raises(ValueError):
        xt.read_macros(tmp_path / 'no.xlsm')
    path = wb.export_budget(tmp_path / 'b', project, [('甲橋', budget())], vba)
    assert path.suffix == '.xlsm'
    with zipfile.ZipFile(path) as z:
        assert z.read('xl/vbaProject.bin') == vba and 'macroEnabled' in z.read('[Content_Types].xml').decode()
        assert '[0]!計算表自動分頁' in z.read('xl/drawings/vmlDrawing4.vml').decode() and b'legacyDrawing' in z.read('xl/worksheets/sheet4.xml')
    assert load_workbook(path)['數量計算'].sheet_properties.codeName == '工作表2'
    cells = _formula_cells(path)
    assert cells['數量計算', 'E5'] == ('=ROUND(daan(C5),2)', 2.28)
    assert '#' not in str([v for _f, v in cells.values()])


def test_lists_round_trip(project, tmp_path):
    b = budget()
    path = wb.export_lists(tmp_path / 'l', project, [('甲橋', b), ('乙/橋', m.BridgeBudget(assumed=[m.Row('旗手', '2')]))])
    back = wb.read_lists(path)
    assert list(back) == ['甲橋', '乙/橋'] and back['甲橋'].to_dict() == b.to_dict()
    book = load_workbook(path)
    assert book['甲橋']['G5'].value == '=ROUND(0.35*3+1.234,2)' and '$B$' in book['甲橋']['G10'].value       # 改工期時數量跟著變
    book['甲橋']['G10'] = 6                                                                            # 承包商直接改數字
    book.save(path)
    assert wb.read_lists(path)['甲橋'].assumed[0].expr == '6'


def _bridge(tmp_path, project, name='01.甲橋'):
    f = tmp_path / 'sheet' / name
    folders.ensure(f)
    m.save_project(f.parent, project)
    return f


def test_drawing_and_status(project, tmp_path):
    from bridgerepair.core import cad_export
    f = _bridge(tmp_path, project)
    assert drawing.table_for_folder(f, '甲橋') is None
    dxf_status.record_export(f, tmp_path / 'a.dxf', [])
    assert dxf_status.check(f) is None
    m.save_bridge(f, budget())
    assert '維修一覽表' in dxf_status.check(f).reason
    table = drawing.table_for_folder(f, '甲橋')
    res = [cad_export.export_zwcad_package(None, '甲橋', {}, export_dir=tmp_path / k, sheet_no=3, list_table=t) for k, t in (('x', None), ('y', table))]
    assert res[1].page_count == res[0].page_count + 1 and len(res[1].page_checks) == res[0].page_count
    import ezdxf
    texts = [e.dxf.text for e in ezdxf.readfile(res[1].dxf_path).modelspace().query('TEXT')]
    assert '甲橋 修復數量計算' in texts and 'S-3a' in texts and '壹.一.1' in texts and '橋下淨高:2.05m' in texts
    assert '預計4天可完成' in ''.join(texts)
    off = budget()
    off.in_drawing = False
    m.save_bridge(f, off)
    assert drawing.table_for_folder(f, '甲橋') is None


def test_table_pages_fit_and_keep_all_rows(project):
    from bridgerepair.core.cad.package import _entity_boxes
    b = budget()
    b.direct = [m.Row('混凝土剝落(鋼筋裸露)修補', '1.5', str(i), '很長的構件名稱' * (i % 5), '說明' * (i % 9)) for i in range(1, 60)]
    doc, plan, pages = drawing.preview_doc(drawing.list_table('長表橋', b, project), 1, 2)
    msp = doc.modelspace()
    nums = [e.dxf.text for e in msp.query('TEXT') if e.dxf.text.isdigit() and int(e.dxf.text) < 60]
    assert len(pages) > 1 and nums == [str(i) for i in range(1, 60)]
    assert drawing.table_page_count(plan, drawing.list_table('長表橋', b, project)) == len(pages)
    boxes = [r[2] for r in _entity_boxes(doc)]
    assert boxes and min(b[0] for b in boxes) >= -0.01 and max(b[2] for b in boxes) <= plan.sheet_width_m + 0.01
    for p in pages:                                             # 表格與說明都在標題欄之上
        oy = plan.model_origin_of_page(p)[1]
        ys = [e.dxf.start.y for e in msp.query('LINE') if oy <= e.dxf.start.y <= oy + plan.sheet_height_m]
        assert min(ys) > oy + plan.title_bar_h_m


def test_rows_from_annotations(project):
    a = lambda i, no, **k: an.DefectAnnotation(id=i, view='plan', x=0, y=0, target_no=no, **{'width': 2, 'height': 1.5, 'repair_type': an.REPAIR_TYPE_REBAR, **k})  # noqa: E731
    rows = m.rows_from_annotations([a('1', 'No.1', component_code='S1'), a('2', 'No.1', component_code='S2'), a('3', 'No.2', method='自訂工法，詳圖ST-3')], project.contract)
    assert [(r.no, r.component, r.item, r.expr, r.drawing) for r in rows] == [('1', 'S1、S2橋面板', '混凝土剝落(鋼筋裸露)修補', '2*1.5*2', 'ST-9a'), ('2', '', '自訂工法', '2*1.5', 'ST-3')]


def test_dialog(project, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.budget_panel import BudgetBridge, BudgetPanel
    folders_ = [_bridge(tmp_path, project, n) for n in ('01.甲橋', '02.乙橋')]
    an.save_annotations(folders_[0], [an.DefectAnnotation(id='1', view='plan', x=0, y=0, width=2, height=1.5, repair_type=an.REPAIR_TYPE_REBAR, target_no='No.1', component_code='S1')])
    dlg = BudgetPanel(m.load_project(folders_[0].parent), [BudgetBridge(f'k{i}', n, f, '東勢鄉') for i, (n, f) in enumerate(zip(('甲橋', '乙橋'), folders_))],
                       folders_[0].parent, tmp_path / 'out', current='k0')
    assert dlg.tabs.currentIndex() == 1 and dlg.dirty() and dlg.export_budget_btn.isEnabled()      # 圖面標註直接帶入
    assert dlg._is_checked(dlg.bridges[0]) and not dlg._is_checked(dlg.bridges[1]) and dlg.budget.direct[0].expr == '2*1.5'
    dlg.days_spin.setValue(4)
    assert dlg.assumed_table.rowCount() and all(r.item for r in dlg.budget.assumed)      # 假設工程依過去編法帶入
    dlg.assumed_table.clear_rows()
    dlg._set_active(dlg.assumed_table)
    dlg.search_edit.setText('貨車 3.9')
    assert dlg.item_table.rowCount() == 1
    dlg.item_table.cellDoubleClicked.emit(0, 0)
    dlg.assumed_table.item(0, 1).setText('8*工期')
    assert dlg.assumed_table.item(0, 2).text() == '32.00' and m.bridge_totals(dlg.budget, dlg.project.contract) == (3003, 32 * 479)
    dlg.bridge_table.setCurrentCell(1, 1)
    assert dlg.budget.empty and dlg.assumed_table.rowCount() == 0
    dlg.bridge_table.setCurrentCell(0, 1)
    assert dlg.assumed_table.rowCount() == 1
    dlg.tabs.setCurrentIndex(3)
    assert dlg.used_table.rowCount() == 2
    path = wb.export_lists(tmp_path / 'l', dlg.project, dlg.chosen())
    dlg.budget.assumed.clear()
    dlg._apply_lists({'k0': wb.read_lists(path)['甲橋']}, with_direct=False)
    assert dlg.budget.assumed[0].expr == '8*工期' and dlg.dirty() and dlg.save() and not dlg.dirty()
    assert m.load_bridge(folders_[0]).days == 4 and not (folders_[1] / folders.BASIC / m.BRIDGE_FILE).exists()
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: None)
    assert not dlg.load_contract(tmp_path / 'none.xml')
    assert '尚未填寫契約金額上限' in dlg.warn_lbl.text()
    dlg.limit_spin.setValue(10)
    dlg._collect_contract()
    assert dlg.project.cap == 10 and '超過派工上限' in dlg.warn_lbl.text()
    (folders_[1] / folders.BASIC / m.BRIDGE_FILE).write_text('{壞', encoding='utf-8')            # 損壞的檔案不列入、不覆蓋
    bad = BudgetPanel(dlg.project, [BudgetBridge('k1', '乙橋', folders_[1])], folders_[0].parent, tmp_path)
    assert not bad.bridges and bad.save() and (folders_[1] / folders.BASIC / m.BRIDGE_FILE).read_text(encoding='utf-8') == '{壞'


def test_page_switches_sheets_and_saves(project, tmp_path):
    from types import SimpleNamespace as NS_
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.budget_page import BudgetPage
    fs = {('s', 1): _bridge(tmp_path, project), ('s', 2): _bridge(tmp_path, project, '02.乙橋')}
    rows = [NS_(sheet=a, label=f'0{i}.{n}', name=n, values={'township': '東勢鄉'}, book='b', key=(a, i)) for a, i, n in (('s', 1, '甲橋'), ('s', 2, '乙橋'), ('空表', 3, '丙橋'))]
    page = BudgetPage(lambda b: fs.get(b.key))
    page.open(rows, 's', rows[1])
    first = page.panel
    assert first.project.contract.total == 500000 and first.budget.place == '東勢鄉' and first.out_dir == fs['s', 1].parent / '預算書'
    assert page.current_row() is rows[1] and [page.sheet_box.itemText(i) for i in range(2)] == ['s', '空表']
    page.step(1)
    assert page.current_row() is rows[0]
    page.select(rows[1])
    first.tabs.setCurrentIndex(2)
    first.days_spin.setValue(7)
    first.reload_requested.emit()                               # 放棄修改：回到檔案內容，停在同一座橋與分頁
    assert page.panel is not first and page.panel.budget.days == 0 and page.current_row() is rows[1] and page.panel.tabs.currentIndex() == 2
    page.panel.days_spin.setValue(3)
    page.sheet_box.setCurrentText('空表')                       # 換工作表自動儲存
    page._pick_sheet()
    assert page.panel is None and '請先建檔' in page.message.text() and page.current_row() is None and page.save()
    assert m.load_bridge(fs['s', 2]).days == 3
    page.open([], '', None)
    assert page.panel is None and '開啟' in page.message.text()
