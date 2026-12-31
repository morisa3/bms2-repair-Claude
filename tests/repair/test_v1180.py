"""11.80：出圖說明的常用模組與 [鋼筋外露構件] 標籤。"""
import pytest

from bridgerepair.core import cad_export, note_modules as nm, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import REPAIR_TYPE_VEG, DefectAnnotation

REBAR, SOIL, STEEL = nm.BUILTIN


def ann(code='1S1-1', **kw):
    return DefectAnnotation(id=code, view='plan', x=1, y=5, width=1, height=1, target_no='No.2', component_code=code, **kw)


def numbers(text):
    return [ln.strip().split('.')[0] for ln in text.splitlines()[1:]]


def test_add_and_remove_keep_numbers_and_unit_note_last():
    text = nm.add(nm.add(sl.DEFAULT_GENERAL_NOTE, STEEL), SOIL)
    assert numbers(text) == ['1', '2', '3', '4'] and [nm.has(text, m) for m in nm.BUILTIN] == [False, True, True]
    assert text.splitlines()[2].strip() == f'2.{STEEL.text}' and text.splitlines()[-1].strip().startswith('4.除另有註明外')
    assert nm.add(text, SOIL) == text and nm.remove(nm.remove(text, STEEL), SOIL) == sl.DEFAULT_GENERAL_NOTE
    assert nm.remove(sl.DEFAULT_GENERAL_NOTE, STEEL) == sl.DEFAULT_GENERAL_NOTE
    assert nm.add('', SOIL) == f'說明:\n  1.{SOIL.text}' and nm.add('自行填寫', SOIL) == f'自行填寫\n  1.{SOIL.text}'


def test_edited_or_older_wording_is_still_the_same_module():
    text = nm.add(sl.DEFAULT_GENERAL_NOTE, STEEL).replace('3元', '5.5元')
    assert nm.has(text, STEEL) and not nm.has(text, SOIL)
    old = nm.resolve(nm.STANDARD_NOTE, '主梁、橫隔梁與橋面板')
    assert nm.has(old, REBAR) and nm.remove(old, REBAR) == sl.DEFAULT_GENERAL_NOTE


def test_tag_follows_annotations():
    assert nm.rebar_components([ann('1G2'), ann('1S1-1'), ann('A1', repair_type=REPAIR_TYPE_VEG)]) == '主梁與橋面板' and nm.rebar_components(None) == ''
    plan = sl.SheetLayoutPlan(notes_text=nm.add(nm.STANDARD_NOTE, SOIL))
    assert nm.TAG in plan.general_note                                       # 還沒計算
    plan.note_parts = '橋面板'
    assert '構件為橋面板，' in plan.general_note and nm.TAG not in plan.general_note
    plan.note_parts = ''
    assert '鋼筋外露' not in plan.general_note and numbers(plan.general_note) == ['1', '2', '3']


def test_drawing_uses_the_tag():
    lay = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15)
    lay.block_of(sl.BLOCK_NOTES).visible, lay.notes_text = True, nm.add(nm.STANDARD_NOTE, STEEL)
    base = {'spans': '1', 'length': '15', 'full_width': '8.5', 'girder_type': 'T型梁', 'girder_count': '4'}

    def note(anns):
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', dict(base), scale=100, annotations=anns, layout_plan=lay)
        return next(e.plain_text() for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('說明')).replace('\n', '').replace(' ', '')
    assert '維修構件為主梁，' in note([ann('1G2')]) and STEEL.text in note([ann('1G2')])
    assert '維修構件' in note([]) and '鋼筋外露維修構件' not in note([]) and '4.' not in note([])
    assert nm.TAG in lay.to_dict()['notes_text']


def test_module_file():
    assert nm.load() == list(nm.BUILTIN)
    nm.save([nm.Module('甲', '乙')])
    assert nm.load() == [nm.Module('甲', '乙')]
    nm.save([])
    assert nm.load() == []                                                  # 全部刪掉不會又跑回來
    nm.MODULES_FILE.write_text('[1]', encoding='utf-8')
    assert nm.load() == list(nm.BUILTIN)


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_dialog(app, monkeypatch):
    from bridgerepair.ui import notes_dialog as ui
    d = ui.NotesDialog(nm.STANDARD_NOTE, '橋面板', 22, (12, 78))
    boxes = [b for _m, b in d.boxes]
    assert [b.isChecked() for b in boxes] == [True, False, False] and '橋面板' in d.tag_lbl.text() and not d.tag_lbl.isHidden()
    boxes[2].click()
    boxes[0].click()
    assert STEEL.text in d.edit.toPlainText() and nm.TAG not in d.edit.toPlainText() and d.tag_lbl.isHidden()
    d.edit.undo()
    assert boxes[0].isChecked()                                             # 復原後勾選跟著變

    def edit(self):
        self.add()
        self.table.item(3, 0).setText('交通維持')
        self.table.item(3, 1).setText('施工期間維持單側通行。')
        self.move(-1)
        self.accept()
        return 1
    monkeypatch.setattr(ui.ModulesDialog, 'exec', edit)
    d.edit_modules()
    assert [b.text() for _m, b in d.boxes][2] == '交通維持' and nm.load()[2].text == '施工期間維持單側通行。'


def test_canvas_keeps_auto_note_and_can_drop_the_rebar_line(app, monkeypatch):
    from bridgerepair.ui import sheet_layout_canvas as ui
    c = ui.SheetLayoutComposer()
    c.set_plan(layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15))
    c._cad_source = {'annotations': [ann('1S1-1')]}
    act = []
    monkeypatch.setattr(ui.NotesDialog, 'exec', lambda self: act.append(self.edit.toPlainText()) or [b.click() for m, b in self.boxes if m.name in pick] or 1)
    pick = ()
    c.edit_notes()
    assert act[0] == nm.STANDARD_NOTE and c.plan().notes_text == '' and '橋面板' in c.plan().general_note        # 沒改：仍隨標註更新
    pick = (REBAR.name,)
    c.edit_notes()
    assert c.plan().notes_text == c.plan().general_note == sl.DEFAULT_GENERAL_NOTE                               # 取消勾選後不會又自動加回
    c.edit_notes()
    pick = (SOIL.name,)
    c.edit_notes()
    assert nm.TAG in c.plan().notes_text and SOIL.text in c.plan().general_note
    c.deleteLater()
