"""v6.00：照片重新命名的分組標籤、序號與流水號。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from bridgerepair.core import photo_naming as pn
from bridgerepair.core.annotations import DefectAnnotation


@pytest.mark.parametrize('stem, parts', [
    ('04.A1橋台鋼筋外露01', (4, 'A1橋台鋼筋外露', 1)),
    ('02.橋左側照', (2, '橋左側照', 0)),
    ('06.1D-2-1~4-3橫隔梁鋼筋外露', (6, '1D-2-1~4-3橫隔梁鋼筋外露', 0)),
    ('03.S1-L,R 混凝土剝落鋼筋外露01', (3, 'S1-L,R 混凝土剝落鋼筋外露', 1)),
    ('DSCN0001', (0, 'DSCN0001', 0)),
    ('20260114_橋01', (0, '20260114_橋01', 0)),
])
def test_split_and_join(stem, parts):
    assert pn.split_stem(stem) == parts and pn.join_stem(*parts) == stem


def test_toggle_tags_keep_order_and_replace_same_group():
    body = ''
    for group, tag in (('劣化', '鋼筋外露'), ('構件', '橋台'), ('位置', 'A1'), ('方位', '下游')):
        body = pn.toggle_tag(body, group, tag)
    assert body == 'A1橋台下游鋼筋外露'
    assert pn.toggle_tag(body, '劣化', '混凝土剝落鋼筋外露') == 'A1橋台下游混凝土剝落鋼筋外露'
    assert pn.toggle_tag(body, '方位', '下游') == 'A1橋台鋼筋外露'
    # 舊檔名的寫法也能判讀並取代
    assert pn.toggle_tag('1D1-3,2-1 隔梁鋼筋外露', '構件', '橫隔梁') == '1D1-3,2-1 橫隔梁鋼筋外露'
    assert pn.toggle_tag('S1-4L~10L護欄損傷', '位置', 'S1-L') == 'S1-L護欄損傷'


def test_position_tags_from_annotations():
    anns = [DefectAnnotation(id=str(i), component_code=c, location_text=t) for i, (c, t) in enumerate((
        ('1G1', '1G1-9~10'), ('1G2', '1G1-9~10'), ('橋面／護欄(上構)', '橋梁路面'), ('1D2-1', '')))]
    assert pn.position_tags(anns) == ['1G1-9~10', '1D2-1']


@pytest.fixture
def folder(tmp_path):
    QApplication.instance() or QApplication([])
    for n in ('01.橋頭近照', '02.橋左側照', '03.A1橋台鋼筋外露01', 'DSCN0001', 'DSCN0002'):
        Image.new('RGB', (32, 24)).save(tmp_path / f'{n}.jpg')
    return tmp_path


def _dialog(folder, *names, **kw):
    from bridgerepair.ui.photo_rename_dialog import PhotoRenameDialog
    return PhotoRenameDialog([folder / f'{n}.jpg' for n in names], **kw)


def test_single_dialog_continues_numbers(folder):
    d = _dialog(folder, 'DSCN0001', positions=['1G1-9~10', 'A1'])
    assert d.no_spin.value() == 4
    for key in (('位置', 'A1'), ('構件', '橋台'), ('劣化', '鋼筋外露')):
        d.tag_btns[key].click()
    assert d.stems() == ['04.A1橋台鋼筋外露02'] and d.tag_btns['構件', '橋台'].isChecked()   # 接續同名照片
    d.tag_btns['位置', '1G1-9~10'].click()
    assert d.stems() == ['04.1G1-9~10橋台鋼筋外露01'] and not d.tag_btns['位置', 'A1'].isChecked()
    d.tail_spin.setValue(0)                            # 自行調整後不再自動帶入
    d.tag_btns['位置', 'A1'].click()
    assert d.stems() == ['04.A1橋台鋼筋外露']
    d._use_fixed(2, '橋左側照')
    assert d.stems() == ['02.橋左側照'] and '已有' in d.err_lbl.text() and not d.ok_btn.isEnabled()
    d._use_fixed(2, '橋右側照')
    assert d.ok_btn.isEnabled()
    d.name_edit.setText('A1:裂縫')
    assert not d.ok_btn.isEnabled()


def test_existing_name_is_unchanged_until_edited(folder):
    d = _dialog(folder, '03.A1橋台鋼筋外露01')
    assert d.stems() == ['03.A1橋台鋼筋外露01'] and d.ok_btn.isEnabled() and d.tag_btns['位置', 'A1'].isChecked()
    d.tag_btns['位置', 'A2'].click()
    assert d.stems() == ['03.A2橋台鋼筋外露01']


def test_batch_dialog_and_rename(folder):
    from bridgerepair.ui.photo_viewer import batch_rename_photo_files
    d = _dialog(folder, 'DSCN0001', 'DSCN0002')
    d.tag_btns['構件', '橋面板'].click()
    d.tag_btns['劣化', '鋼筋外露'].click()
    assert d.stems() == ['04.橋面板鋼筋外露01', '05.橋面板鋼筋外露02']
    d.step_cb.setChecked(False)
    assert d.stems() == ['04.橋面板鋼筋外露01', '04.橋面板鋼筋外露02'] and d.ok_btn.isEnabled()
    d.tail_spin.setValue(0)
    assert '重複' in d.err_lbl.text() and not d.ok_btn.isEnabled()
    d.tail_spin.setValue(1)
    batch_rename_photo_files(d._paths, d.stems())
    assert (folder / '04.橋面板鋼筋外露02.jpg').is_file() and not (folder / 'DSCN0002.jpg').exists()
