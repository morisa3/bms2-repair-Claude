"""11.50：標準圖勾選與自動判斷、縣市範本、115 年版型、封面 .scr 清除舊內容。"""
import json
import re

import ezdxf
import pytest

from bridgerepair.core import counties, cover_sheet as cs, general_sheets as gs, std_drawings as sd
from tests.repair.test_v730 import _rows

ST = cs._entries(counties.load('雲林縣')['catalog']['ST'])


def _texts(doc):
    return [e.dxf.text for e in doc.modelspace().query('TEXT')]


def _with(*methods, n=1):
    rows = _rows(n)
    for r in rows:
        r.works = gs.detect(list(methods))
    return rows


@pytest.mark.parametrize('methods, want', [
    (['混凝土剝落(鋼筋裸露)修補，詳圖ST-9a'], {'ST-9a'}),
    (['UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b'], {'ST-9b'}),
    (['混凝土剝落(鋼筋裸露)修補'], {'ST-9a'}),
    (['UHPC混凝土剝落(鋼筋裸露)修補'], {'ST-9b'}),
    (['蜂窩、混凝土剝落(鋼筋未裸露)修補'], {'ST-10'}),
    (['裂縫寬度大於0.3mm修補'], {'ST-11'}),
    (['金屬橋欄杆，鋼管(單管)加高'], {'ST-5c'}),
    (['金屬橋欄杆，鋼管(雙管)加高'], {'ST-4'}),
    (['紐澤西護欄重作+金屬橋欄杆，鋼管(單管)加高'], {'ST-1', 'ST-5b', 'ST-6'}),
    (['紐澤西護欄(Tpye-B)重作+金屬橋欄杆，鋼管(單管)加高，詳圖ST-1'], {'ST-1', 'ST-5a', 'ST-6'}),
    (['紐澤西護欄(Type-A)重作+鋼管加高'], {'ST-1', 'ST-5b', 'ST-6'}),
    (['紐澤西護欄(Type-B)重作+鋼管加高，詳圖ST-1、ST-5a'], {'ST-1', 'ST-5a', 'ST-6'}),
    (['紐澤西式護欄(Type-B)重作，詳圖ST-1', '鋼管加高'], {'ST-1', 'ST-5a', 'ST-6'}),
    (['紐澤西式護欄(Type-B)重作，詳圖ST-1', '既有橋護欄鋼管加高'], {'ST-1', 'ST-5c', 'ST-6'}),
    (['既有橋護欄鋼管加高，詳圖ST-5c'], {'ST-5c'}),
    (['蜂窩及混凝土剝落(鋼筋未外露)修補'], {'ST-10'}),
    (['混凝土剝落(鋼筋未外露)修補'], {'ST-10'}),
    (['紐澤西式護欄(TYPE-A)重作，詳圖ST-1'], {'ST-1', 'ST-6'}),
    (['角鋼縱向伸縮縫更換', '齒型伸縮縫更換'], {'ST-7', 'ST-8'}),
    (['護欄滑板伸縮縫'], {'ST-12'}),
    (['碳纖維貼片補強'], {'ST-13'}),
    (['鋼橋油漆塗裝'], {'ST-14a', 'ST-14b'}),
    (['支承除銹及油漆'], {'ST-14c'}),
    (['橋面、橋台、護欄洩水孔泥沙及伸縮縫清理', '金屬護欄損傷修復(更換)', '植生清理'], set()),
])
def test_standard_drawings_follow_methods(methods, want):
    assert sd.used(ST, [methods]) == want


def test_standard_drawings_unknown_bridges_and_own_entries():
    codes = {n for n, _t in ST}
    assert sd.used(ST, [None, None]) == codes and sd.used(ST, []) == codes
    assert sd.used(ST, [None, ['裂縫修補']]) == {'ST-11'}
    assert sd.used([*ST, ('ST-20', '特殊構件詳圖')], [['裂縫修補']]) == {'ST-11', 'ST-20'}
    assert sd.used([('ST-3', '裂縫修補詳圖'), ('ST-4', '植筋詳圖')], [['裂縫修補']]) == {'ST-3'}      # 其他縣市的圖號


def test_catalog_draws_only_ticked(tmp_path):
    rows, st = _with('裂縫寬度大於0.3mm修補', n=2), cs.CoverState()
    names = {n: t for k in cs.STD_KEYS for n, t in cs._entries(st.catalog[k])}
    text = _texts(cs.draw_cover(rows, st)[0])
    assert names['ST-11'] in text and names['ST-1'] not in text and {names[n] for n in ('T-1', 'T-2', 'M-1', 'M-8')} <= set(text)
    st.marks = {'ST-11': False, 'ST-7': True, 'T-1': False, 'M-1': False}
    text = _texts(cs.draw_cover(rows, st)[0])
    assert names['ST-7'] in text and not {names[n] for n in ('ST-11', 'T-1', 'M-1')} & set(text)
    st.marks |= {'T-2': False}
    text = _texts(cs.draw_cover(rows, st)[0])
    assert not any(t.startswith('T.') for t in text)                      # 整類取消時分類標題也不列
    cs.save_state(tmp_path, st, rows)
    assert cs.load_state(tmp_path).marks == st.marks


def test_layout_matches_115_standard_sheets():
    rows = _rows(3)
    doc, sheets = cs.draw_cover(rows, cs.CoverState())
    assert [sheets.frame_point(i) for i in range(7)] == [pytest.approx((0, 60.4 - 60.4 * i)) for i in range(7)]
    t = {e.dxf.text: e.dxf.align_point if e.dxf.hasattr('align_point') else e.dxf.insert for e in doc.modelspace().query('TEXT')}
    assert t['ST-1'].x == pytest.approx(45.87, abs=.05) and t['ST-1'].y == pytest.approx(44.3, abs=.35)
    assert t['M-8'].y > cs.LIST_LOW and t['橋1'].y > 60                    # A-0 仍有維修橋梁表


def test_old_saved_state_moves_to_new_catalog(tmp_path):
    f = tmp_path / cs.STATE_FILE
    f.write_text(json.dumps({'schema': 'bridgerepair.cover/1', 'titles': {'dispatch': '第3次'}, 'catalog': {**cs._OLD_CATALOG, 'T': 'T-1 自訂'},
                             'tweaks': {'ST': {'dx': 2.0}, 'table': {'dy': 1.0}, 'S': {'dx': 1.0}, 'stage': {'dx': 1.0}}}, ensure_ascii=False), encoding='utf-8')
    st = cs.load_state(tmp_path)
    assert cs._entries(st.catalog['ST']) == ST and st.catalog['T'] == 'T-1 自訂' and st.titles['dispatch'] == '第3次'
    assert set(st.tweaks) == {'table', 'stage'}
    st.set_tweak('ST', 1.0, 0.0)
    cs.save_state(tmp_path, st, _rows(1))
    raw = json.loads(f.read_text(encoding='utf-8'))
    assert set(raw['catalog']) == {'T'} and cs.load_state(tmp_path).tweaks == st.tweaks


def test_county_templates(tmp_path):
    st = cs.CoverState()
    assert counties.names() == ['雲林縣'] and counties.guess('嘉義縣政府') == '雲林縣'
    st.titles.update(agency='嘉義縣政府', project='嘉義縣116年度橋梁維修工程', dispatch='第2次')
    st.catalog['ST'] = 'ST-1 裂縫詳圖'
    st.set_tweak('date', 1.0, 0.0)
    img = tmp_path / 'p.png'
    img.write_bytes(b'x')
    st.set_block('general2', next(b['key'] for b in gs.specs()['general2']['blocks'] if b['type'] == 'image'), {'image': str(img)})
    st.marks = {'ST-1': False, 'M-2': False}
    cs.save_county(st, '嘉義縣')
    img.unlink()
    assert counties.names() == ['雲林縣', '嘉義縣'] and counties.guess('嘉義縣政府') == '嘉義縣'
    now = cs.CoverState()
    now.titles['project'], now.titles['dispatch'], now.checked = '雲林縣政府117年度橋梁維修工程', '第5次', ['a']
    new = cs.use_county(now, '嘉義縣')
    assert new.titles['project'] == '嘉義縣117年度橋梁維修工程' and new.titles['agency'] == '嘉義縣政府' and new.titles['dispatch'] == '第5次'
    assert new.catalog['ST'] == 'ST-1 裂縫詳圖' and new.tweaks == st.tweaks and new.checked == ['a'] and new.marks == {'M-2': False}
    assert all((counties.USER_DIR / b['image']).is_file() for b in new.blocks.values()) and new.blocks
    assert cs.default_titles(agency='嘉義縣政府', year='118')['project'] == '嘉義縣118年度橋梁維修工程'
    assert cs.default_titles(agency='臺南市政府', year='118')['project'] == '臺南市政府118年度橋梁維修工程'
    assert cs.load_state(tmp_path / '新', county='嘉義縣').catalog['ST'] == 'ST-1 裂縫詳圖'
    back = cs.use_county(new, '雲林縣')
    assert cs._entries(back.catalog['ST']) == ST and not back.tweaks and not back.blocks
    # 換過縣市再恢復自己的設定，不會混入範本
    new.tweaks = {}
    cs.save_state(tmp_path, new, _rows(1))
    assert cs.load_state(tmp_path).county == '嘉義縣' and not cs.load_state(tmp_path).tweaks
    counties.remove('嘉義縣')
    assert counties.names() == ['雲林縣'] and not list(counties.USER_DIR.iterdir())
    assert counties.clean_name(' ..\\a/b:縣 ') == 'ab縣'


def test_scr_clears_only_exported_pages(tmp_path):
    path = cs.export_cover(_with('油漆', n=2), cs.CoverState(pages={'rebar': False}), tmp_path)
    scr = (tmp_path / cs.SCR_NAME).read_bytes().decode('cp950')
    lines = scr.splitlines()
    clear = [i for i, t in enumerate(lines) if 'bms_t' in t]
    assert len(clear) == 6 * 3 and max(clear) < lines.index('-INSERT')
    boxes = [tuple(map(float, re.findall(r'\(list (-?[\d.]+) (-?[\d.]+)\)', lines[i])[0])) for i in clear[::3]]
    assert boxes == [pytest.approx((.5, 60.4 - 60.4 * i + 3.9)) for i in range(6)]
    assert all('(cons -4 "<NOT") (cons 0 "INSERT")' in lines[i] and '簽名稿' in lines[i] for i in clear[::3])
    for t in lines:
        if t.startswith('('):
            bare = re.sub(r'"(?:\\.|[^"\\])*"', '', t)
            assert bare.count('(') == bare.count(')') and len(t) < 2000
    big = [e for e in ezdxf.readfile(path).modelspace().query('TEXT') if e.dxf.height > 20]
    assert [e.dxf.text for e in big] == ['A-0', 'A-1', 'A-2', 'A-3', 'A-4', 'A-5'] and {e.dxf.layer for e in big} == {cs.FRAME_LAYER}


def test_composer_ticks_and_county(tmp_path, monkeypatch):
    pytest.importorskip('PySide6')
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from bridgerepair.ui.cover_composer import PAGE_ROLE, CoverComposer, CoverSource
    from bridgerepair.ui.std_sheet_page import StdSheetPage
    app = QApplication.instance() or QApplication([])
    c, rows = CoverComposer(), _with('裂縫寬度大於0.3mm修補', n=2)
    c.source = lambda: CoverSource(rows, cs.load_state(tmp_path), tmp_path, tmp_path / 'out', '測試')
    page = StdSheetPage(c)
    c.resize(1300, 800)
    c.show()
    page.show()
    app.processEvents()

    def ticked():
        return {it.data(PAGE_ROLE)[1] for it in map(page.list.item, range(page.list.count())) if it.checkState() == Qt.CheckState.Checked} - {''}

    def tick(key, code, on):
        it = next(i for i in map(page.list.item, range(page.list.count())) if i.data(PAGE_ROLE) in ((key, code), [key, code]))
        it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        app.processEvents()
    assert ticked() == {'ST-11', 'T-1', 'T-2', *(f'M-{i}' for i in range(1, 9))} and not page.auto_btn.isEnabled()
    tick('ST', 'ST-7', True)
    tick('M', '', False)
    assert ticked() == {'ST-11', 'ST-7', 'T-1', 'T-2'} and cs.load_state(tmp_path).marks['ST-7'] and page.auto_btn.isEnabled()
    c.undo()
    assert 'M-1' in ticked()
    page.auto_btn.click()
    assert 'ST-7' not in ticked() and not c.data.state.marks
    # 縣市
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    c._commit(catalog={**c.data.state.catalog, 'T': 'T-9 反光標誌'}, tweaks={'date': {'dx': 1.0}})
    assert c.county_btn.save('嘉義縣') and c.data.state.county == '嘉義縣' and '嘉義縣' in c.county_btn.text()
    assert not c.reset_btn.isEnabled()                                      # 恢復預設以該縣市範本為準
    c.use_county('雲林縣')
    assert 'T-1' in ticked() and not c.data.state.tweaks and cs.load_state(tmp_path).county == '雲林縣'
    c.undo()
    assert 'T-9' in ticked() and c.data.state.county == '嘉義縣' and c.data.state.tweaks
    assert [a.text() for a in c.county_btn.menu_for().actions() if a.isCheckable()] == ['雲林縣', '嘉義縣（自訂）']
    c.county_btn.delete('嘉義縣')
    assert c.data.state.county == '雲林縣' and 'T-9' in ticked()
    page.close()
    c.close()
    c.deleteLater()
    app.processEvents()
