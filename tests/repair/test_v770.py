"""v7.70：照片與缺失編號的對應——判斷規則、手動指定、批次改名、提醒。"""
from __future__ import annotations

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication

from .test_v480 import BRIDGE
from .test_v740 import _plan

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core.annotations import REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, DefectAnnotation
from bridgerepair.core.cad import photo_match as pm


def _app():
    return QApplication.instance() or QApplication([])


def ann(i, no, code='', loc='', refs=(), rtype=REPAIR_TYPE_REBAR):
    return DefectAnnotation(id=str(i), target_no=no, component_code=code, location_text=loc, photo_refs=list(refs), repair_type=rtype)


def photos(*names, folder='/x'):
    return [{'filename': f, 'caption': f.rsplit('.', 1)[0].replace('_', ' '), 'path': f'{folder}/{f}'} for f in names]


def m(fn, anns, names=()):
    r = pm.match_photo(photos(fn)[0]['caption'], anns, fn, names)
    return r.nos, r.source


GIRDERS = [ann(1, 'No.1', '1G1'), ann(2, 'No.2', '2G1'), ann(3, 'No.3', '1G12'), ann(4, 'No.4', 'A1')]


@pytest.mark.parametrize('fn, nos', [
    ('1G1主梁剝落.jpg', ['No.1']), ('2G1主梁剝落.jpg', ['No.2']), ('1G12主梁剝落.jpg', ['No.3']), ('03.A1橋台鋼筋外露01.jpg', ['No.4']),
    ('01_2G1-主梁剝落.jpg', ['No.2']), ('1G1-0.7L~2.2L剝落.jpg', ['No.1'])])
def test_component_code_decides(fn, nos):
    assert m(fn, GIRDERS) == (nos, pm.SRC_AUTO)


def test_link_to_other_span_is_not_shared():
    """跨號不是排序編號：1G1 的關聯不可套到 2G1。"""
    anns = [ann(1, 'No.1', refs=['1G1主梁剝落.jpg']), ann(2, 'No.2', refs=['2G1主梁剝落.jpg'])]
    assert m('1G1主梁剝落.jpg', anns) == (['No.1'], pm.SRC_MANUAL)
    assert m('2G1主梁剝落.jpg', anns) == (['No.2'], pm.SRC_MANUAL)


def test_loose_link_skips_other_existing_photo():
    names = ('01.主梁剝落.jpg', '02.主梁剝落.jpg')
    anns = [ann(1, 'No.1', refs=[names[0]]), ann(2, 'No.2')]
    assert m(names[0], anns, names)[0] == ['No.1']
    assert m(names[1], anns, names)[1] != pm.SRC_MANUAL
    assert m('05.主梁剝落.jpg', anns, ('05.主梁剝落.jpg',)) == (['No.1'], pm.SRC_MANUAL)     # 在檔案總管改了排序編號


def test_no_guess_when_tied_or_different_component():
    same = [ann(1, 'No.1', '1G1'), ann(2, 'No.2', '1G1')]
    assert m('1G1剝落.jpg', same) == ([], pm.SRC_UNSURE)
    assert m('IMG_0012.jpg', GIRDERS) == ([], pm.SRC_UNSURE)
    assert m('3G4主梁剝落.jpg', GIRDERS) == ([], pm.SRC_UNSURE)
    assert m('橋頭照.jpg', GIRDERS) == ([], pm.SRC_BASIC)
    assert m('木本植生.jpg', [*same, ann(3, 'No.3', 'A2', rtype=REPAIR_TYPE_VEG)]) == (['No.3'], pm.SRC_AUTO)


def test_number_in_name():
    assert m('No.4 剝落.jpg', GIRDERS) == (['No.4'], pm.SRC_NAME)
    assert m('No.1、No.2 剝落.jpg', GIRDERS) == (['No.1', 'No.2'], pm.SRC_NAME)
    assert m('No.1 2G1主梁剝落.jpg', GIRDERS) == (['No.2'], pm.SRC_AUTO)         # 重新編號後檔名是舊的
    assert pm.format_cad_photo_caption('No.1 2G1主梁剝落', GIRDERS, 'x.jpg') == '%%UNo.2 2G1主梁剝落'
    assert m('No.9 剝落.jpg', GIRDERS)[1] == pm.SRC_UNSURE


def test_missing_file_does_not_borrow_other_photo(tmp_path, monkeypatch):
    from bridgerepair.core.cad import sheet
    from bridgerepair.core.workspace import BridgeData
    monkeypatch.setattr(sheet, 'collect_other_photos', lambda *_a, **_k: photos('b.jpg'))
    plan = _plan([])
    for fn, x in (('a.jpg', 3), ('b.jpg', 30)):
        plan.blocks.append(sl.LayoutBlock(id=fn, kind=sl.BLOCK_PHOTO, label='', x=x, y=10, width=15, height=12.9, photo_filename=fn))
    doc, _active = cad_export.build_preview_dxf_doc(BridgeData(tmp_path), '橋', dict(BRIDGE), annotations=[], layout_plan=plan)
    caps = [e.dxf.insert.x for e in doc.modelspace() if e.dxftype() == 'MTEXT' and e.plain_text().strip() == 'b']
    assert len(caps) == 1 and caps[0] == pytest.approx(30, abs=0.5)


def test_batch_rename_keeps_links_and_frames():
    _app()
    from bridgerepair.ui.overview_panel import OverviewPanel
    panel = OverviewPanel()
    sd = panel.section_diagram
    sd.set_annotations([ann(1, 'No.1', refs=['01.jpg']), ann(2, 'No.2', refs=['02.jpg'])])
    plan = sd.layout_composer._plan
    plan.blocks = [b for b in plan.blocks if b.kind != sl.BLOCK_PHOTO]
    sl.sync_photo_blocks(plan, photos('01.jpg', '02.jpg'))
    first, second = plan.blocks_of(sl.BLOCK_PHOTO)
    first.x, second.x = 5.0, 40.0
    assert panel.rename_photo_refs({'01.jpg': '02.jpg', '02.jpg': '03.jpg'}) == 2
    assert [a.photo_refs for a in sd.annotations()] == [['02.jpg'], ['03.jpg']]
    sd.sync_sheet_layout_photos(photos('02.jpg', '03.jpg'))
    assert {b.photo_filename: b.x for b in plan.blocks_of(sl.BLOCK_PHOTO)} == {'02.jpg': 5.0, '03.jpg': 40.0}
    panel.deleteLater()


def test_dialog_and_apply():
    _app()
    from bridgerepair.ui.photo_link_dialog import AUTO, OFF, PhotoLinkDialog
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    sd = SectionDiagramWidget()
    anns = [ann(1, 'No.1', '1G1'), ann(2, 'No.2', '1G1'), ann(3, 'No.3', 'A1')]
    ph = photos('1G1剝落a.jpg', '1G1剝落b.jpg', 'A1剝落.jpg')
    sd.set_annotations(anns)
    c = sd.layout_composer
    c.sync_photos(ph)
    for b in c._plan.blocks_of(sl.BLOCK_PHOTO):
        b.visible = True
    c.set_cad_preview_source(data=None, excel_values={}, annotations=sd.annotations())
    c._refresh_status()
    assert [fn for _p, fn in c.unsure_photos()] == ['1G1剝落a.jpg', '1G1剝落b.jpg'] and '2 張待確認' in c.photo_links_btn.text()
    d = PhotoLinkDialog(c._photo_matches(), sd.annotations(), select='1G1剝落b.jpg')
    assert d.table.currentRow() == 1 and d.buttons[0].text() == '請選擇…' and d.buttons[2].text() == 'No.3'
    d.toggle_no(0, 'No.2')
    d.toggle_no(1, 'No.2')
    d.toggle_no(1, 'No.1')
    d.set_choice(2, OFF)
    assert d.buttons[1].text() == 'No.1、No.2' and d.buttons[2].text() == '不標編號'
    sd._layout_photos = lambda: ph
    c.apply_photo_links(d.choices())
    refs = {a.target_no: a.photo_refs for a in sd.annotations()}
    assert refs == {'No.1': ['1G1剝落b.jpg'], 'No.2': ['1G1剝落a.jpg', '1G1剝落b.jpg'], 'No.3': []}
    c.set_cad_preview_source(data=None, excel_values={}, annotations=sd.annotations())
    assert [x.caption for _p, _b, x in c._photo_matches()] == ['No.2 1G1剝落a', 'No.1、No.2 1G1剝落b', 'A1剝落'] and not c.unsure_photos()
    # 不標編號會存檔；改回自動判斷則清除指定
    back = sl.SheetLayoutPlan.from_dict(c._plan.to_dict())
    assert [b.photo_no_label for b in back.blocks_of(sl.BLOCK_PHOTO)] == [False, False, True]
    c.apply_photo_links({f['filename']: AUTO for f in ph})
    assert not any(a.photo_refs for a in sd.annotations()) and not any(b.photo_no_label for b in c._plan.blocks)
    sd.undo_annotations()
    assert any(a.photo_refs for a in sd.annotations())
    d.deleteLater()
    sd.deleteLater()


def test_export_check_lists_photos():
    _app()
    from bridgerepair.ui.export_check_dialog import ExportCheckDialog, ExportReport
    r = ExportReport(photos=[(0, 'IMG_1.jpg')])
    d = ExportCheckDialog(r)
    assert r.needs_confirm and d.tree.topLevelItem(0).child(0).text(0).endswith('：IMG_1.jpg')
