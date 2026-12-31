"""11.70：工法拆項範本可編輯、可自訂，並隨樣態檔匯出匯入。"""
import json

import pytest

from bridgerepair.core import annotations as an, repair_type_store as store
from bridgerepair.core.budget import barrier, breakdown as bd, duration, model as m
from bridgerepair.core.budget.contract import Contract, Item

NAMES = [('鋼筋，SD280W，植筋，D16', '孔', 200), ('鋼筋，SD280W，加工及組立', 'KG', 30), ('結構用混凝土，210kgf/cm2，第1型水泥', 'M3', 3000), ('鋼製模板', 'M2', 500),
         ('普通模板，一般工程用', 'M2', 400), ('構造物打除，鋼筋混凝土', 'M3', 2000), ('金屬橋欄杆，鋼管(單管)', 'M', 900), ('塊狀護欄重作', 'M', 1)]
CONTRACT = Contract(title='115年度斗六橋梁維修工程', groups=[['一', '橋梁維修工程']], items=[Item(f'壹.一.{i}', n, u, p, '一') for i, (n, u, p) in enumerate(NAMES, 1)])
BLOCK = bd.Template('塊狀護欄重作', 'M', '塊狀護欄 重作\n塊狀 新作', '', [bd.Part('舊護欄打除', '打除', '0.3*0.9', 'M3'), bd.Part('鋼製模板', '', '1.2+0.6', 'M2'), bd.Part('錨座', '', '1/3', '處', bd.ALWAYS, True)])


def ann(i, method, unit='m', height=14.4):
    return an.DefectAnnotation(id=str(i), view='plan', target_no=f'No.{i}', width=.5, height=height, repair_type=an.REPAIR_TYPE_OTHER, method=method, unit=unit)


def edited(name, **per):
    items = bd.templates()
    t = next(t for t in items if t.name == name)
    for p in t.parts:
        p.per = per.get(p.name, p.per)
    return items


def test_edited_builtin_is_used_and_length_does_not_follow_hole_count():
    items = edited('TYPE-A', **{'16φ鋼筋植筋': '8'})
    items[0].parts.insert(0, bd.Part('構造物打除，鋼筋混凝土', '', '0.25', 'M3'))
    bd.set_user(items)
    rows = m.rows_from_annotations([ann(1, '紐澤西式護欄(TYPE-A)重作，詳圖ST-1')], CONTRACT)
    assert rows[3].item == NAMES[1][0]                                      # 鋼筋 KG，不是排在前面的植筋
    assert [r.expr for r in rows[:3]] == ['14.4', '0.25*14.4', '8*14.4'] and rows[1].item == NAMES[5][0] and rows[0].unit == 'M'
    assert duration.work_of(m.BridgeBudget(direct=rows), '斗六').barrier == 14.4                # 不是 8*14.4/10
    assert [t.name for t in bd.changed(bd.templates())] == ['TYPE-A']                             # 沒改的不另存
    assert barrier.rows(CONTRACT, 'TYPE-B', barrier.GENERAL, '10')[1].expr == '10*10'


def test_old_rows_without_heading_still_give_length():
    b = m.BridgeBudget(direct=[m.Row(NAMES[0][0], '144', '1', '橋護欄', '', 'ST-1')])
    assert duration.work_of(b, '斗六').barrier == 14.4


def test_custom_method():
    bd.set_user([*bd.templates(), BLOCK])
    rows = m.rows_from_annotations([ann(1, '塊狀護欄重作+鋼管加高，詳圖ST-2'), ann(2, '塊狀護欄重作', 'm2')], CONTRACT)
    assert [(r.item, r.expr) for r in rows[:5]] == [('塊狀護欄重作+鋼管加高', '14.4'), (NAMES[5][0], '0.3*0.9*14.4'), ('鋼製模板', '(1.2+0.6)*14.4'), ('錨座', '5'), (NAMES[6][0], '14.4')]
    assert rows[0].drawing == 'ST-2' and rows[5].item == '塊狀護欄重作' and not rows[5].unit         # 單位不同：照原本對契約工項
    assert bd.template_for('塊狀 護欄 新作').name == '塊狀護欄重作' and bd.template_for('塊狀護欄修補') is None
    assert bd.template_for('紐澤西護欄重作').name == 'TYPE-A'
    assert m.rows_from_annotations([ann(1, '塊狀護欄重作')], Contract())[1].item == '舊護欄打除'


@pytest.mark.parametrize('change, why', [
    (dict(name=''), '不可空白'), (dict(name='TYPE-A'), '重複'), (dict(words=''), '辨識文字'), (dict(words='護'), '至少 2 個字'), (dict(parts=[]), '至少要有一個工項'),
    (dict(parts=[bd.Part('', '', '1')]), '沒有工項名稱'), (dict(parts=[bd.Part('甲', '', '0')]), '大於 0'), (dict(parts=[bd.Part('甲', '', '2*工期')]), '大於 0')])
def test_problem(change, why):
    assert why in bd.problem([*bd.templates(), bd.replace(BLOCK, **change)])[1]
    assert bd.problem([*bd.templates(), BLOCK]) is None


def test_store_round_trip_and_bad_data(tmp_path):
    bd.set_user([*edited('TYPE-B', 鋼製模板='2', **{'普通模板，一般工程用': '2'}), BLOCK])
    store.save_options([], {}, {})                                          # 只存樣態時，拆項範本保留
    got = store.read_breakdowns(store.OPTIONS_FILE)
    assert [t.name for t in got] == ['TYPE-B', '塊狀護欄重作'] and got[1] == BLOCK
    raw = [{'name': '壞的', 'words': '甲乙', 'parts': [{'name': '甲', 'per': 'abc'}]}, 'x', {'name': '好的', 'unit': '?', 'words': '甲乙', 'parts': [{'name': '甲', 'per': 2, 'when': '?'}, 3]}]
    assert [(t.name, t.unit, t.parts) for t in bd.from_data(raw)] == [('好的', 'M', [bd.Part('甲', '', '2')])] and bd.from_data({}) == []
    old = tmp_path / 'old.json'
    old.write_text(json.dumps({'schema': store.SCHEMA, 'repair_types': []}), encoding='utf-8')
    assert store.read_breakdowns(old) == []


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_editor(app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from bridgerepair.ui import breakdown_dialog as ui
    d = ui.BreakdownDialog(bd.templates(), CONTRACT)
    assert d.table.rowCount() == 7 and d.table.item(0, ui.HIT).text() == NAMES[0][0] and d.table.item(2, ui.HIT).text() == '契約沒有'
    assert not d.name_edit.isEnabled() and not d.del_btn.isEnabled()
    d.table.item(0, ui.PER).setText('12')
    d.duplicate()
    assert d.items[0].parts[0].per == d.items[2].parts[0].per == '12' and d.name_edit.isEnabled()
    said = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: said.append(a[2]))
    d.accept()
    assert '辨識文字' in said[0] and not d.result()
    d.name_edit.setText('塊狀護欄重作')
    d.words_edit.setPlainText('塊狀護欄  重作\n\n')
    d.table.selectRow(0)
    d.pick(NAMES[5][0])                                                     # 換掉選取的列，數量保留
    d.pick(NAMES[6][0])                                                     # 沒有選取：加到最後
    d.table.item(d.table.rowCount() - 1, ui.PER).setText('1')
    d.table.item(1, ui.UNIT).setText('M')
    assert d.table.item(1, ui.HIT).text().startswith('⚠ 契約單位是')
    d.table.selectRow(2)
    d.remove_part()
    d.accept()
    assert d.result() and [p.name for p in d.items[2].parts][::6] == [NAMES[5][0], NAMES[6][0]] and d.items[2].words == '塊狀護欄 重作' and d.items[2].parts[0].per == '12'
    d.list.setCurrentRow(0)
    d.reset()
    d.list.setCurrentRow(2)
    d.delete()
    assert d.items[0].parts == bd.builtin('TYPE-A').parts and len(d.items) == 2


def test_import_with_types_and_direct_edit(app, tmp_path, monkeypatch):
    from bridgerepair.ui import repair_type_dialog as ui
    path = store.write_options(tmp_path / 'a.json', [{'key': '塗裝', 'name': '塗裝', 'unit': 'm2'}], {}, {}, [*bd.templates(), BLOCK])
    d = ui.RepairTypeDialog()
    assert d.import_file(path) == (1, 0) and d.import_breakdowns(path) == 1 and d.import_breakdowns(path) == 0 and len(bd.templates()) == 2      # 儲存前不生效
    ui.save_repair_options(*d.result_options(), d.breakdowns)
    assert bd.template_for('塊狀護欄重作') is not None
    monkeypatch.setattr(ui.BreakdownDialog, 'exec', lambda self: self.items[0].parts.pop() or 1)
    assert ui.edit_breakdowns()
    assert store.read_options(store.OPTIONS_FILE)[0][0]['key'] == '塗裝' and [t.name for t in store.read_breakdowns(store.OPTIONS_FILE)] == ['TYPE-A', '塊狀護欄重作']
    from types import SimpleNamespace
    bd.set_user([])
    assert ui.load_repair_options(SimpleNamespace(repair_types=[], deterioration_options={}, method_options={})) == '' and len(bd.templates()) == 3


def test_panel_follows_template_unless_edited(app, tmp_path):
    from bridgerepair.core.annotations import save_annotations
    from bridgerepair.ui import budget_panel as bp, repair_type_dialog as ui
    fs = [tmp_path / '斗六' / n for n in ('01.甲橋', '02.乙橋')]
    for f in fs:
        save_annotations(f, [ann(1, '紐澤西式護欄(TYPE-A)重作')])
    panel = bp.BudgetPanel(m.Project(contract=CONTRACT, title=CONTRACT.title), [bp.BudgetBridge(f.name, f.name[3:], f, '', '') for f in fs], fs[0].parent, tmp_path)
    one, two = panel.budgets.values()
    two.direct[1].expr = '99'
    ui.save_repair_options([], {}, {}, edited('TYPE-A', **{'16φ鋼筋植筋': '8'}))
    assert one.direct[1].expr == '8*14.4' and two.direct[1].expr == '99' and panel._stale == {fs[1].name}
    panel.deleteLater()


def test_pick_dialog_lists_custom_methods(app):
    from bridgerepair.ui.barrier_dialog import BarrierDialog
    bd.set_user([*bd.templates(), bd.replace(BLOCK, name='橋面版切除', unit='M2', words='橋面版 切除')])
    d = BarrierDialog(CONTRACT)
    assert d.kind_box.count() == 3 and d.drain.text() == '另計不銹鋼排水孔' and d.component.text() == '橋護欄' and d.env_box.isEnabled()
    d.kind_box.setCurrentIndex(2)
    d.length.setText('3')
    assert d.component.text() == '' and not d.env_box.isEnabled() and d.drain.isHidden() and d.length_lbl.text().startswith('面積')
    assert [(r.item, r.unit) for r in d.rows[:1]] == [('橋面版切除', 'M2')] and len(d.rows) == 4
