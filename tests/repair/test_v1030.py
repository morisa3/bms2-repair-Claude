"""v10.30：一處缺失寫多個維修工法。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core import annotations as an  # noqa: E402
from bridgerepair.core import qty_table as qt  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402
from bridgerepair.core.budget.contract import Contract, Item  # noqa: E402

A, B, C = '混凝土剝落(鋼筋裸露)修補', '矽烷／矽氧烷滲透型撥水劑塗裝', '支承墊除銹及油漆塗裝'
LONG = '防蝕表面處理，(高壓水清除表面污物、殘留塗裝及除銹WJ-4級)'
CONTRACT = Contract('115年度北港橋梁維修工程', 'X', groups=[['一', '工程']],
                    items=[Item('壹.一.1', A, 'M2', 3193, '一'), Item('壹.一.2', B, 'M2', 479, '一'), Item('壹.一.3', C, '處', 1636, '一'), Item('壹.一.4', LONG, 'M2', 399, '一')])
NAMES = [i.name for i in CONTRACT.items]
REF = A + '，詳圖ST-9a'


@pytest.fixture(autouse=True)
def names():
    qt.set_contract_names(NAMES)
    yield
    qt.set_contract_names(())


def ann(i, no, method, **k):
    return an.DefectAnnotation(**{'id': str(i), 'view': 'plan', 'x': 0, 'y': 0, 'width': 15, 'height': .4, 'repair_type': an.REPAIR_TYPE_REBAR, 'target_no': no, 'component_code': 'S1-L護欄', 'method': method, **k})


@pytest.mark.parametrize('text,want', [
    (f'{REF}\n{B}', [REF, B]), (f'{B}\n{REF}', [B, REF]), (f'{REF}、{B}', [REF, B]), (f'{A}\n{B}\n{LONG}', [A, B, LONG]),
    (f'{A[:8]}\n{A[8:]}，\n詳圖ST-9a\n{B[:9]}\n{B[9:]}', [REF, B]), (LONG[:7] + '\n' + LONG[7:], [LONG]), (f'{LONG}\n{A}', [LONG, A]),
    (f'{REF}\n自訂工法', [REF, '自訂工法']), ('自訂甲；\n自訂乙', ['自訂甲', '自訂乙']), ('自訂的長\n工法名稱', ['自訂的長工法名稱']), (f'{A}\n(含防鏽)', [f'{A}(含防鏽)']),
    (f'{REF}\n{REF}', [REF]), ('', ['']), (f'{A}，詳ST-9a\n聚脲材塗裝', [f'{A}，詳ST-9a', '聚脲材塗裝']), (f'{A}，詳見圖ST-9a\n{B}', [f'{A}，詳見圖ST-9a', B]),
    (f'{A}，\n詳ST-9a', [f'{A}，詳ST-9a'])])
def test_split(text, want):
    assert qt.split_methods(text) == want


def test_budget_and_drawing_agree():
    anns = [ann(1, 'No.1', REF), ann(2, 'No.2', f'{REF}\n{B}'), ann(3, 'No.3', f'{REF}\n{B}\n{C}', width=2)]
    rows = m.rows_from_annotations(anns, CONTRACT)
    assert [(r.item, r.no, r.expr) for r in rows] == [(A, '1~3', '15*0.4*2+2*0.4'), (B, '2、3', '15*0.4+2*0.4'), (C, '3', '')]      # 以處計價的留白待填
    table = qt.build_repair_qty_rows(anns)
    assert [(r.item_name, r.qty) for r in table[:2]] == [(r.item, r.qty(0)) for r in rows[:2]] and len(table) == 3
    one = m.rows_from_annotations([anns[1]], CONTRACT)                      # 使用者的例子
    assert [(r.item, r.no, r.component, r.drawing, r.qty(0)) for r in one] == [(A, '2', 'S1橋護欄', 'ST-9a', 6), (B, '', '', '', 6)]
    assert m.bridge_totals(m.BridgeBudget(direct=one), CONTRACT)[0] == 6 * (3193 + 479)


def test_add_in_note_dialog():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    dlg = AnnotationNoteDialog(ann(1, 'No.2', ''))
    box = dlg.meth_add_box
    pick = lambda n: box.activated.emit(box.findText(n))  # noqa: E731
    pick(B)
    app.processEvents()
    assert dlg.meth_edit.text() == f'{REF}\n{B}' and box.currentIndex() == -1 and not box.currentText()
    pick(A)
    pick(B)                                                 # 已有的不重複加入
    got = dlg.result_annotation()
    assert got.method == f'{REF}\n{B}' and B in dlg.preview.toPlainText() if hasattr(dlg.preview, 'toPlainText') else got.method == f'{REF}\n{B}'


def test_contract_names_file(tmp_path):
    m.save_project(tmp_path, m.Project(contract=CONTRACT))
    assert m.contract_names(tmp_path) == NAMES and m.contract_names(tmp_path / 'x') == []
    (tmp_path / m.PROJECT_FILE).write_text('壞', encoding='utf-8')
    assert m.contract_names(tmp_path) == []


@pytest.mark.parametrize('slash', ['/', ' / ', '／'])
def test_half_width_slash_and_railing_side(slash):
    """v10.30.001：半形斜線也對得到契約；S1-LO 是護欄外側。"""
    from bridgerepair.core.budget import duration as du
    text = f'{REF}\n矽烷{slash}矽氧烷滲透型撥水劑塗裝'
    rows = m.rows_from_annotations([ann(1, 'No.2', text, component_code='', location_text='S1-LO')], CONTRACT)
    assert [(r.item, r.component) for r in rows] == [(A, 'S1橋護欄'), (B, '')]
    b = m.BridgeBudget(direct=rows)
    assert not m.bridge_issues(b, CONTRACT) and du.top_only(b) and du.work_of(b, '北港').normal == 6


@pytest.mark.parametrize('ref', ['詳ST-9a', '詳圖ST-9a', '詳見圖ST-9a', '詳如ST-9a', '詳見ST-9a'])
@pytest.mark.parametrize('names_', [NAMES, []])
def test_reference_wording(ref, names_):
    """v10.30.002：圖說附註的寫法不影響拆分；圖面數量表與預算書一致。"""
    qt.set_contract_names(names_)
    anns = [ann(1, 'No.2', f'{A}，{ref}\n聚脲材塗裝'), ann(2, 'No.3', f'{REF}\n聚脲材塗裝')]
    rows = m.rows_from_annotations(anns, CONTRACT)
    assert [(r.item, r.no, r.drawing, r.qty(0)) for r in rows] == [(A, '2、3', 'ST-9a', 12), ('聚脲材塗裝', '', '', 12)]
    assert [(r.item_name, r.qty) for r in qt.build_repair_qty_rows(anns)] == [(A, 12), ('聚脲材塗裝', 12)]


@pytest.mark.parametrize('text,want', [('1D1-3,2-1,2-2,3-1~3-4', 'S1橫隔梁'), ('1D1-3、2-1~2', 'S1橫隔梁'), ('2S1-1,1-2', 'S2橋面板'), ('1G1-3~5,8~9', 'S1主梁'), ('1D1-3、另詳現場', '1D1-3、另詳現場')])
def test_short_component_list(text, want):
    from bridgerepair.core.budget import components as cp
    assert cp.label(cp.places(ann(1, 'No.4', REF, component_code='', location_text=text))) == want


def test_same_item_twice_counts_once():
    one, = m.rows_from_annotations([ann(1, 'No.2', f'{A}，詳ST-9a\n{REF}')], CONTRACT)
    assert one.qty(0) == 6 and [r.qty for r in qt.build_repair_qty_rows([ann(1, 'No.2', f'{A}，詳ST-9a\n{REF}')])] == [6]
    one, = m.rows_from_annotations([ann(1, 'No.2', f'{REF}\n{A}加強型；\n{A}')], CONTRACT)
    assert one.qty(0) == 6
