"""11.60：標準圖圖號依圖目錄自動遞補，各橋圖面與表格的「詳圖ST-x」一起更換。"""
import pytest

from bridgerepair.core import cover_sheet as cs, dxf_status, folders, std_drawings as sd, std_numbers as sn
from bridgerepair.core.annotations import REPAIR_TYPE_CRACK, REPAIR_TYPE_REBAR, DefectAnnotation, save_annotations
from bridgerepair.core.budget import drawing, model as m, workbooks as wb
from bridgerepair.core.cad_export import build_preview_dxf_doc, format_group_callout
from tests.repair.test_v1000 import project

REBAR, WALL = '混凝土剝落(鋼筋裸露)修補，詳圖ST-9a', '紐澤西式護欄(TYPE-A)重作，詳圖ST-1'


@pytest.fixture(autouse=True)
def _no_sheet():
    yield
    sn.set_sheet(None)


def _bridge(sheet, label, *methods, rtype=REPAIR_TYPE_REBAR):
    f = folders.ensure(sheet / label)
    save_annotations(f, [DefectAnnotation(id=f'R{i}', target_no=f'No.{i}', repair_type=rtype, method=t) for i, t in enumerate(methods, 1)])
    return f


def _tick(sheet, **marks):
    st = cs.load_state(sheet)
    st.marks = {k.replace('_', '-'): v for k, v in marks.items()}
    cs.save_state(sheet, st, [])
    return st


@pytest.mark.parametrize('items, want', [
    ('ST-1 ST-2 ST-3', {'ST-1': 'ST-1', 'ST-2': 'ST-2', 'ST-3': 'ST-3'}),
    ('-ST-1 ST-2 ST-3', {'ST-1': '', 'ST-2': 'ST-1', 'ST-3': 'ST-2'}),
    ('ST-1 -ST-5a ST-5b ST-5c ST-6', {'ST-1': 'ST-1', 'ST-5a': '', 'ST-5b': 'ST-2a', 'ST-5c': 'ST-2b', 'ST-6': 'ST-3'}),
    ('-ST-5a -ST-5b ST-5c -ST-9a ST-9b ST-10', {'ST-5a': '', 'ST-5b': '', 'ST-5c': 'ST-1', 'ST-9a': '', 'ST-9b': 'ST-2', 'ST-10': 'ST-3'}),
    ('ST-3 附圖', {'ST-3': 'ST-1', '附圖': '附圖'}),
])
def test_renumber(items, want):
    assert sd.renumber([(t.lstrip('-'), not t.startswith('-')) for t in items.split()]) == want


def test_full_catalog_keeps_its_numbers():
    codes = cs.std_codes(cs.CoverState(), [])
    assert len(codes) == 29 and all(k == v.upper() for k, v in codes.items())


def test_text_and_column():
    n = sn.Numbers({'ST-1': '', 'ST-5A': 'ST-1', 'ST-6': 'ST-2', 'ST-9A': 'ST-3a', 'ST-9B': 'ST-3b'})
    assert n.text('維修工法:修補，詳圖ST-9a\n備註:另詳見圖ST-6') == '維修工法:修補，詳圖ST-3a\n備註:另詳見圖ST-2'
    assert n.text('重作，詳圖ST-1') == '重作' and n.text('重作，詳圖ST-1、ST-6') == '重作，詳圖ST-2'
    assert n.text('修補，詳ST-99') == '修補' and n.text('詳圖A-6') == '詳圖A-6'          # 目錄已刪掉的圖號不保留；其他分類不動
    assert n.column('ST-1、ST-9a') == 'ST-3a' and n.column('') == '' and n.column('自訂') == '自訂'
    assert n.back('ST-3a、ST-1') == 'ST-9a、ST-5a'
    assert n.missing(['重作，詳圖ST-1', '修補，詳圖ST-9a']) == ['ST-1'] and sn.Numbers().text('詳圖ST-1') == '詳圖ST-1'


def test_drawings_follow_the_catalog(tmp_path):
    sheet = tmp_path / '雲林縣政府' / '斗六'
    a, b = _bridge(sheet, '01.甲橋', REBAR), _bridge(sheet, '02.乙橋', WALL)
    assert sn.of_sheet(sheet).of('ST-9a') == 'ST-3'                      # ST-1、ST-6（植筋）、ST-9a
    ann = DefectAnnotation(id='R1', method=REBAR)
    sn.set_sheet(sheet)
    assert '詳圖ST-3' in format_group_callout([ann], 10.0)
    _tick(sheet, ST_1=False)                                             # 取消 ST-1：後面遞補
    assert '詳圖ST-2' in format_group_callout([ann], 10.0) and '詳圖' not in format_group_callout([DefectAnnotation(id='R2', method=WALL)], 10.0)
    _tick(sheet, ST_1=False, ST_6=False)
    assert '詳圖ST-1' in format_group_callout([ann], 10.0)
    save_annotations(b, [])                                              # 乙橋改掉後重新判斷
    _tick(sheet)
    assert sn.current().codes['ST-9A'] == 'ST-1' and sn.current().codes['ST-1'] == ''
    # 不在總表的資料夾不計入；沒有設定工作表時保留原圖號
    save_annotations(b, [DefectAnnotation(id='R1', method=WALL)])
    sn.set_sheet(sheet, ['01.甲橋'])
    assert sn.current().of('ST-9a') == 'ST-1'
    sn.set_sheet(sheet, ['01.甲橋', '02.乙橋'])
    assert sn.current().of('ST-9a') == 'ST-3'
    sn.set_sheet(None)
    assert '詳圖ST-9a' in format_group_callout([ann], 10.0)
    assert a.is_dir()


def test_dxf_uses_the_bridge_own_sheet(tmp_path):
    from bridgerepair.core import workspace
    from bridgerepair.core.annotations import load_annotations
    f = _bridge(tmp_path / '斗六', '01.甲橋', REBAR)
    data = workspace.load(f)
    doc, _plan = build_preview_dxf_doc(data, '甲橋', {}, annotations=load_annotations(f), include_location=False, include_photos=False)
    text = '\n'.join(e.text if e.dxftype() == 'MTEXT' else e.dxf.text for e in doc.entitydb.values() if e.dxftype() in ('TEXT', 'MTEXT')).replace('\\P', '').replace('\n', '')
    assert '詳圖ST-1' in text and 'ST-9a' not in text


def test_cover_and_drawings_agree(tmp_path):
    sheet = tmp_path / '斗六'
    labels = ['01.甲橋', '02.乙橋', '03.丙橋']
    for label, t in zip(labels, (REBAR, WALL, 'UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b')):
        _bridge(sheet, label, t)
    rows = [cs.CoverRow(f'斗六/{n}', i, values={'name': n[3:]}, works=cs.gs.works_of(sheet / n), built=True) for i, n in enumerate(labels, 1)]
    st = cs.load_state(sheet)
    assert {k.upper(): v for k, v in cs.std_codes(st, rows).items()} == sn.of_sheet(sheet).codes
    rows[1].checked = False                                              # 乙橋不列入
    cs.save_state(sheet, st, rows)
    on = [r for r in rows if r.checked]
    assert cs.std_codes(st, on) == sn.of_sheet(sheet).codes and sn.of_sheet(sheet).of('ST-9b') == 'ST-1b'
    text = [e.dxf.text for e in cs.draw_cover(on, st)[0].modelspace().query('TEXT')]
    assert {'ST-1a', 'ST-1b'} <= set(text) and 'ST-9a' not in text
    # 之後才建檔的橋預設列入，圖面與目錄一致
    _bridge(sheet, '04.丁橋', '碳纖維貼片補強')
    rows.append(cs.CoverRow('斗六/04.丁橋', 4, works=cs.gs.works_of(sheet / '04.丁橋'), built=True))
    again = cs.load_state(sheet)
    cs.apply_state(rows, again)
    assert [r.checked for r in rows] == [True, False, True, True]
    assert cs.std_codes(again, [r for r in rows if r.checked]) == sn.of_sheet(sheet).codes and sn.of_sheet(sheet).of('ST-13') == 'ST-2'
    st.marks = {'ST-9a': False}
    assert any('ST-9a' in t and '甲橋' in t for t in cs.std_warnings(st, on))


def test_right_column_flows_without_gaps():
    def heads(marks):
        doc, _s = cs.draw_cover([cs.CoverRow('a')], cs.CoverState(marks=marks))
        t = {e.dxf.text: e.dxf.insert.y for e in doc.modelspace().query('TEXT') if e.dxf.text[:2] in ('ST', 'T.', 'M.')}
        return t['ST.標準圖'] - t['T.交通工程'], t['T.交通工程'] - t['M.交通安衛環保措施']
    codes = [n for n, _t in cs._entries(cs.CoverState().catalog['ST'])]
    few = heads({n: n == 'ST-1' for n in codes})
    assert few[0] < 5 and few[1] == pytest.approx(heads({})[1], abs=0.5)


def test_list_table_and_excel_roundtrip(tmp_path):
    p, n = project('北港'), sn.Numbers({'ST-1': '', 'ST-9A': 'ST-1', 'ST-9B': ''})
    b = m.BridgeBudget('東勢鄉', '2', 4, direct=[m.Row('混凝土剝落(鋼筋裸露)修補', '1', '1', '橋面板', '剝落', 'ST-9a')])
    t = drawing.list_table('甲橋', b, p, numbers=n)
    assert t.lines[1].cells[4] == 'ST-1' and b.direct[0].drawing == 'ST-9a'
    path = wb.export_lists(tmp_path / 'l', p, [('甲橋', b)], numbers=n)
    from openpyxl import load_workbook
    assert any(c.value == 'ST-1' for ws in load_workbook(path) for c in ws['E'])
    assert wb.read_lists(path)['甲橋'].direct[0].drawing == 'ST-9a'
    assert wb.read_lists(wb.export_lists(tmp_path / 'k', p, [('甲橋', b)]))['甲橋'].direct[0].drawing == 'ST-9a'


def test_renumbered_drawing_needs_export_again(tmp_path):
    sheet = tmp_path / '斗六'
    a, c = _bridge(sheet, '01.甲橋', REBAR), _bridge(sheet, '03.丙橋', '裂縫寬度大於0.3mm修補', rtype=REPAIR_TYPE_CRACK)
    for f in (a, c):
        dxf_status.record_export(f, f / 'x.dxf', [])
        assert dxf_status.check(f) is None
    _bridge(sheet, '02.乙橋', WALL)
    sn.touch()
    assert dxf_status.STD_PART in dxf_status.check(a).reason and dxf_status.check(c) is None      # 沒有引用圖號的橋不受影響


def test_rail_raising_options_reach_the_budget(tmp_path):
    from bridgerepair.core import annotations as an, qty_table
    from bridgerepair.core.budget.contract import Contract, Item
    assert (an.default_deterioration(an.REPAIR_TYPE_OTHER), an.default_method(an.REPAIR_TYPE_OTHER)) == ('橋護欄高度不足', '既有橋護欄鋼管加高，詳圖ST-5c')
    assert an.unit_of(an.REPAIR_TYPE_OTHER) == 'm'
    c = Contract('t', 'X', groups=[['一', '工程']], items=[Item('壹.一.1', '金屬橋欄杆，鋼管(雙管)', 'M', 1, '一'), Item('壹.一.2', '金屬橋欄杆，鋼管(單管)', 'M', 1, '一')])
    options = an.method_options(an.REPAIR_TYPE_OTHER)[:4]
    assert all(len(qty_table.split_methods(t, [i.name for i in c.items])) == 1 for t in options)
    for t, want in zip(options, ('ST-5c', 'ST-5b', 'ST-5a', '')):
        rows = m.rows_from_annotations([DefectAnnotation(id='1', view='plan', width=.5, height=12, repair_type=an.REPAIR_TYPE_OTHER, method=t, unit='m')], c)
        assert rows[-1].item == f'金屬橋欄杆，鋼管({"單管" if want else "雙管"})' and rows[-1].expr == '12' and rows[-1].drawing == want
        assert (rows[0].drawing == 'ST-1') == ('重作' in t)
