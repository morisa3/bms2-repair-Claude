"""11.40：公司圖框、封面表格欄寬、A-2～A-6 一般圖面與各項內容編輯。"""
import json

import ezdxf
import pytest

from bridgerepair.core import cover_sheet as cs, general_sheets as gs, title_frame as tf
from tests.repair.test_v730 import _rows


def _frame_file(path, at=(0.0, 0.0)):
    """仿公司圖框：外框、欄位、固定文字、手寫簽名、簽名圖塊與沒用到的圖塊。"""
    doc = ezdxf.new('R2010')
    m, (x, y) = doc.modelspace(), at
    doc.styles.add('K', font='kaiu.ttf')
    m.add_lwpolyline([(x, y + .37), (x + 78, y + .37), (x + 78, y + 54.38), (x, y + 54.38)], close=True, dxfattribs={'const_width': .2})
    m.add_line((x, y + 3.49), (x + 78, y + 3.49))
    m.add_line((x + 66.3, y + .37), (x + 66.3, y + 3.49))
    m.add_text('某年度橋梁維修工程', height=.6, dxfattribs={'insert': (x + 25.14, y + 2.5)})
    m.add_text('複核', height=.5, dxfattribs={'insert': (x + 66.5, y + .8)})
    m.add_line((x + 67.5, y + 2.2), (x + 68.5, y + 2.9))                       # 手寫簽名
    for name in ('sign1', 'unused'):
        doc.blocks.new(name).add_line((0, 0), (1.5, .6))
    m.add_blockref('sign1', (x + 67.5, y + .8))
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(path)
    return path


def _texts(doc):
    return [e.dxf.text for e in doc.modelspace().query('TEXT')]


# ------------------------------------------------------------ 圖框
def test_frame_is_read_without_signatures_and_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(tf, 'FRAME_DIR', tmp_path / 'cad')
    _frame_file(tmp_path / 'cad' / '斗六圖框' / '0.dxf', at=(100, 50))
    sheet = tmp_path / '斗六待維修橋梁總表'
    sheet.mkdir()
    fr = tf.active(sheet)
    assert fr.frame.project == '某年度橋梁維修工程' and len(fr.frame.signs) == 2 and not fr.sign
    assert [p for p in fr.frame.prims if p[0] == 'P'][0][1][0] == (0, .37)              # 換算成插入點起算
    assert len(list(tf.CACHE.glob('*.json'))) == 1
    tf._load.cache_clear()
    monkeypatch.setattr(tf, 'extract', lambda p: pytest.fail('應使用快取'))
    assert tf.active(sheet).frame.prims == fr.frame.prims
    assert tf.active(tmp_path / '北港總表') is None
    tf.save_config(sheet, sign=True)
    assert tf.active(sheet).sign
    tf.save_config(sheet, on=False)
    assert tf.active(sheet) is None and tf.read_config(sheet)['sign']


def test_other_drawings_are_rejected(tmp_path):
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (5, 5))
    doc.saveas(tmp_path / 'x.dxf')
    (tmp_path / 'y.dxf').write_text('不是圖檔', encoding='utf-8')
    for name in ('x.dxf', 'y.dxf'):
        with pytest.raises(tf.FrameError):
            tf.load(tmp_path / name)


def test_frame_on_repair_sheets_and_list_pages(tmp_path):
    from bridgerepair.core.cad.constants import FRAME_LAYER
    from bridgerepair.core.cad.primitives import _draw_sheet_frames, _setup_doc
    from bridgerepair.core.sheet_layout import SheetLayoutPlan
    fr = tf.ActiveFrame(tf.load(_frame_file(tmp_path / 'f.dxf')))
    for scale in (50, 100, 200):
        doc = ezdxf.new('R2010')
        _setup_doc(doc)
        plan = SheetLayoutPlan(scale=scale, page_count=2)
        _draw_sheet_frames(doc.modelspace(), plan, '甲橋', 3, fr)
        texts = _texts(doc)
        assert texts.count('複核') == 2 and not any(t.startswith('比例') for t in texts) and '甲橋 修復示意圖(二)' in texts
        x, y = plan.model_origin_of_page(1)
        borders = list(doc.modelspace().query(f'LWPOLYLINE[layer=="{FRAME_LAYER}"]'))
        assert len(borders) == 4                                        # 每頁外框與技師執業圖記欄
        p = borders[2].get_points('xy')[0]
        assert p == pytest.approx((x + .6026 * plan.k, y + (.473 + .37) * plan.k), abs=1e-3)


# ------------------------------------------------------------ 封面橋梁表
def test_long_cells_get_wider_columns():
    rows = _rows(8)
    base = cs.fit_table(_rows(3))
    assert base.edges[0] - base.left == pytest.approx(cs.SIDE_W)
    rows[0].values.update(kind='1@35M+1@35.5M+3@35M+1@35.5M+1@35M+1@35.5M 預力I型梁橋', corrosion='碳鋼暫無資料、鋅暫無資料')
    fit = cs.fit_table(rows)
    keys = [c[0] for c in cs.COLUMNS]
    width = dict(zip(keys, (b - a for a, b in zip(fit.edges, fit.edges[1:]))))
    old = dict(zip(keys, (b[2] - a[2] for a, b in zip(cs.COLUMNS, cs.COLUMNS[1:]))))
    assert width['scale'] > old['scale'] and width['corrosion'] > old['corrosion']
    assert fit.left >= cs.TABLE_MIN_X and fit.edges[-1] <= cs.TABLE_MAX_X + .01
    for key, lines in fit.cells.items():                                   # 每一格都不必縮字
        size = cs.SCALE_H if key == 'scale' else cs.CELL_H
        assert all(cs.text_w(t, size) <= width[key] - cs.CELL_PAD + .01 for cell in lines for t in cell), key
    doc, sheets = cs.draw_cover(rows, cs.CoverState())
    assert all(e.dxf.width == 1 for e in doc.modelspace().query('TEXT[layer=="1"]') if e.dxf.handle in sheets.page_handles[0])


def test_very_long_cells_wrap_and_split_pages():
    rows = _rows(14)
    for r in rows:
        r.values.update(kind='1@35M+1@35.5M+' * 6 + '預力I型梁橋', landmark='雲林縣某某鄉某某村某某路一段一百二十三號旁' * 2)
    fit = cs.fit_table(rows)
    assert len(fit.cells['scale'][0]) > 2 and fit.need(0) > cs.ROW_MIN
    doc, sheets = cs.draw_cover(rows, cs.CoverState())
    assert 'A-0a' in sheets.codes
    for it in sheets.items:
        x, y = sheets.model_origin_of_page(it.page)
        assert x < it.box[0] and it.box[2] < x + 79.4 and y + sheets.title_bar_h_m < it.box[1], it.key
    assert all(f'S-{i}' in _texts(doc) for i in range(1, 15))


# ------------------------------------------------------------ 一般圖面
def test_all_general_sheets_fit_and_match_company_positions():
    doc, sheets = cs.draw_cover(_rows(3), cs.CoverState())
    assert sheets.codes == ('A-0', 'A-1', 'A-2', 'A-3', 'A-4', 'A-5', 'A-6') and not sheets.notes
    assert [sheets.frame_point(i) for i in range(2, 7)] == list(gs.POSITIONS)
    texts = _texts(doc)
    assert {'一般說明(一)', '一般說明(二)', '施工安全風險評估(一)', '施工安全風險評估(二)', '鋼筋彎曲埋入及搭接長度表'} <= set(texts)
    for it in sheets.items:
        x, y = sheets.model_origin_of_page(it.page)
        assert x + .8 < it.box[0] and it.box[2] < x + 78.6 and y + sheets.title_bar_h_m < it.box[1] and it.box[3] < y + 54.7, it.key
    assert list(sheets.photos) == [3]
    origins = [sheets.model_origin_of_page(p) for p in range(7)]
    assert not [1 for i, a in enumerate(origins) for b in origins[i + 1:] if abs(a[0] - b[0]) < 79.4 and abs(a[1] - b[1]) < 55.4]


@pytest.mark.parametrize('methods, assumed, access, rebar, kinds', [
    (['裂縫灌注環氧樹脂'], ['施工架搭設'], '', False, ['臨路', '施工架', '臨河']),
    (['紐澤西護欄重作(TYPE-A)'], [], '工作船', True, ['模板', '鋼筋', '工作船', '混凝土', '臨路', '臨河']),
    (['植筋，D13'], ['高空作業車租用'], '', True, ['模板', '鋼筋', '高空作業車', '混凝土', '臨路', '臨河']),
    (['鋼筋除鏽及斷面修復', '金屬護欄更新重作'], [], '', False, ['臨路', '施工架', '臨河']),
])
def test_sheets_follow_repair_items(methods, assumed, access, rebar, kinds):
    w = gs.detect(methods, assumed, access)
    assert w.known and gs.needs_rebar([w]) == rebar and gs.risk_kinds([w]) == kinds
    assert gs.needs_rebar([gs.Works()]) and gs.needs_rebar([gs.Works(), gs.detect(['植筋'])]) and not gs.needs_rebar([gs.Works(), gs.detect(['油漆'])])


def test_pages_renumber_and_catalog_follows():
    rows, st = _rows(2), cs.CoverState()
    for r in rows:
        r.works = gs.detect(['油漆'])
    doc, sheets = cs.draw_cover(rows, st)
    assert sheets.codes[-1] == 'A-5' and '鋼筋彎曲埋入及搭接長度表' not in _texts(doc)
    st.pages = {'rebar': True, 'general2': False}
    doc, sheets = cs.draw_cover(rows, st)
    assert sheets.page_ids[2:] == ('general1', 'risk1', 'risk2', 'rebar') and sheets.names[-1] == '鋼筋彎曲埋入及搭接長度表' and sheets.codes[-1] == 'A-5'
    entries = cs.a_entries(st, rows)
    assert ('A-5', '鋼筋彎曲埋入及搭接長度表') in entries and not any('說明(二)' in t for _n, t in entries)
    text = '\n'.join(f'{n} {t}' for n, t in entries).replace('A-3 施工安全風險評估(一)', 'A-3 風險評估') + '\nA-9 另外的圖'
    cs.set_a_entries(st, rows, text)
    assert st.page_name('risk1') == '風險評估' and ('A-9', '另外的圖') in cs.a_entries(st, rows)
    st.pages = {}
    assert '說明(二)' in st.page_name('general2')                         # 沒有出的圖頁保留原本的圖名


def test_catalog_lists_every_bridge_sheet_in_order(tmp_path):
    rows = _rows(3, pages=1)
    rows[0].pages, rows[0].drawings = 4, 2
    rows[1].pages, rows[1].drawings = 2, 1
    st = cs.CoverState()
    want = [('S-1', '橋1 修復示意圖(一)'), ('S-1a', '橋1 修復示意圖(二)'), ('S-1b', '橋1 修復數量計算(一)'), ('S-1c', '橋1 修復數量計算(二)'),
            ('S-2', '橋2 修復示意圖'), ('S-2a', '橋2 修復數量計算'), ('S-3', '橋3 修復示意圖')]
    assert cs.s_entries(st, rows) == want
    texts = [e.dxf.text for e in cs.draw_cover(rows, st)[0].modelspace().query('TEXT')]
    at = [texts.index(t) for _n, t in want]
    assert at == sorted(at) and not any('~S-' in t for t in texts)
    cs.set_s_entries(st, rows, '\n'.join(f'{n} {t}' for n, t in want).replace('橋1 修復數量計算(二)', '器材表'))
    assert list(st.s_names) == [rows[0].key] and cs.s_entries(st, rows)[3] == ('S-1c', '器材表')
    st.s_names[rows[1].key] = [['S-#~S-#a', '舊的合併寫法']]
    cs.save_state(tmp_path, st, rows)
    assert list(cs.load_state(tmp_path).s_names) == [rows[0].key]


def test_bridge_names_in_catalog_can_be_changed():
    rows, st = _rows(3, pages=1), cs.CoverState()
    lines = [f'{n} {t}' for n, t in cs.s_entries(st, rows)]
    cs.set_s_entries(st, rows, '\n'.join(lines))
    assert not st.s_names and not st.s_extra
    cs.set_s_entries(st, rows, '\n'.join([lines[0], 'S-2 二號橋平面圖', 'S-2a 二號橋數量表', lines[2], 'S-90 共用詳圖']))
    assert list(st.s_names) == [rows[1].key] and st.s_extra == 'S-90 共用詳圖'
    rows[1].sheet_no = 7
    assert ('S-7a', '二號橋數量表') in cs.s_entries(st, rows)


def test_table_rows_and_merges():
    rows = [['甲', '1', '2'], ['↑', '3', '4'], ['乙', '5', '6']]
    assert gs.spans(rows)[0, 0] == (2, 1)
    assert gs.insert_row(rows, 1)[1] == ['↑', '', ''] and gs.insert_row(rows, 2, ['a', 'b', 'c'])[2] == ['a', 'b', 'c']
    assert gs.remove_rows(rows, {0}) == [['甲', '3', '4'], ['乙', '5', '6']]
    assert gs.move_row(rows, 0, 1) is None and gs.move_row(rows[1:], 1, 1) is None
    assert gs.move_row([['a'], ['b']], 0, 1) == [['b'], ['a']]
    m = gs.merge_cells(rows, 1, 1, 2, 2)
    assert m[1][1] == '3\n4\n5\n6' and gs.spans(m)[1, 1] == (2, 2)
    assert gs.split_cells(m, 1, 1)[2] == ['乙', '', '']


def test_long_text_shrinks_then_warns():
    st, rows = cs.CoverState(), _rows(1)
    base = gs.spec_block('risk1', 'notes')['text']
    st.set_block('risk1', 'notes', {'text': base + '\n 4.補充說明。'})
    assert not cs.draw_cover(rows, st)[1].notes
    st.set_block('risk1', 'notes', {'text': base + '\n 4.補充說明。' * 20})
    assert '一般說明' in cs.draw_cover(rows, st)[1].notes[0]


def test_state_round_trip_and_bad_values(tmp_path):
    st, rows = cs.CoverState(), _rows(2)
    st.set_heading('A', 'A.共同圖面')
    st.set_heading('S', cs.HEADINGS['S'])
    st.pages = {'risk2': False}
    st.set_block('risk1', 'table', {'rows': [['a'], ['b', 'c', 'd', 'e', 'f', 'g']], 'w': [1, 2]})
    st.set_block('general2', 'plan', {'texts': {'0': 'x', '4': '橋墩'}})
    assert st.headings == {'A': 'A.共同圖面'} and st.blocks['risk1/table'] == {'rows': [['a', '', '', '', ''], ['b', 'c', 'd', 'e', 'f']]}
    cs.save_state(tmp_path, st, rows)
    back = cs.load_state(tmp_path)
    assert (back.headings, back.pages, back.blocks) == (st.headings, st.pages, st.blocks)
    raw = json.loads((tmp_path / cs.STATE_FILE).read_text(encoding='utf-8'))
    raw |= {'blocks': {'no/such': {}, 'risk1/table': 3}, 'pages': {'zz': 1}, 'headings': 'x', 's_names': {'k': [['a']]}}
    (tmp_path / cs.STATE_FILE).write_text(json.dumps(raw), encoding='utf-8')
    back = cs.load_state(tmp_path)
    assert not back.blocks and not back.pages and not back.headings and not back.s_names


def test_export_puts_photo_into_images(tmp_path):
    path = cs.export_cover(_rows(2), cs.CoverState(), tmp_path)
    doc = ezdxf.readfile(path)
    assert not doc.audit().errors
    image, = doc.modelspace().query('IMAGE')
    name = image.image_def.dxf.filename
    assert name.startswith('images\\') and (tmp_path / name.replace('\\', '/')).is_file()
    scr = (tmp_path / cs.SCR_NAME).read_bytes().decode('cp950')
    assert 'ACAD_IMAGE_DICT' in scr and '_Reload' in scr


# ------------------------------------------------------------ 編輯畫面
@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def composer(tmp_path, app):
    from bridgerepair.ui.cover_composer import CoverComposer, CoverSource
    c = CoverComposer()
    rows = _rows(2)
    for r in rows:
        r.works = gs.detect(['油漆'])
    c.source = lambda: CoverSource(rows, cs.load_state(tmp_path), tmp_path, tmp_path / 'out', '測試')
    c.resize(1300, 800)
    c.reload()
    yield c
    c.deleteLater()


def test_pages_can_be_ticked(composer):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    c = composer
    assert c.page_list.count() == 7 and c.sheet_count() == 6 and c.auto_btn.isHidden()
    c.page_list.setCurrentRow(6)
    assert c.canvas.scene is None and '不出圖' in c.canvas.message
    c.page_list.item(6).setCheckState(Qt.CheckState.Checked)
    QApplication.processEvents()
    assert c.sheet_count() == 7 and c.canvas.scene is not None and not c.auto_btn.isHidden()
    c.undo()
    assert c.sheet_count() == 6
    c.redo()
    c.auto_btn.click()
    assert c.sheet_count() == 6 and not c.data.state.pages


def test_every_item_opens_its_own_editor(composer):
    c = composer
    c._commit(pages={'rebar': True})
    before = c._snapshot()
    for it in c._sheets.items:
        if it.key.startswith('table'):
            continue
        dlg = c.item_dialog(it.key)
        c.apply_item(it.key, dlg.content())                              # 沒有修改就不留下任何設定
        dlg.reset()
        c.apply_item(it.key, dlg.content())
        dlg.deleteLater()
    assert c._snapshot() == before


def test_edit_text_table_figure_and_image(composer, tmp_path):
    from PIL import Image
    c = composer
    dlg = c.item_dialog('risk1/table')
    n = len(dlg.rows)
    dlg.add_library('工作船')
    dlg.table.item(n, 0).setText('工作船\n吊掛')
    dlg.table.setCurrentCell(1, 0)
    dlg.remove_rows()
    dlg.table.setCurrentCell(0, 0)
    dlg.remove_rows()
    assert '表頭' in dlg.hint.text()
    dlg.table.setColumnWidth(0, round(6 * dlg.px))
    assert len(dlg.rows) == n and dlg.rows[-1][0] == '工作船\n吊掛'
    c.apply_item('risk1/table', dlg.content())
    assert '吊掛' in _texts(c._doc) and c.data.state.blocks['risk1/table']['w'][0] == pytest.approx(6, abs=.05)
    c.apply_item('general1/notes', {'text': '1. 只有一項'})
    c.apply_item('general2/plan', {'texts': {'4': ''}})
    c.apply_item('S', {'head': 'S.維修橋梁', 'text': 'S-1 改名'})
    assert {'1. 只有一項', 'S.維修橋梁', '改名'} <= set(_texts(c._doc))
    Image.new('RGB', (40, 20)).save(tmp_path / 'new.png')
    c.apply_item('general2/photo', str(tmp_path / 'new.png'))
    (tmp_path / 'new.png').unlink()
    assert '封面圖片' in c._sheets.photos[3][0][0]
    for key in ('general2/photo', 'general2/plan', 'general1/notes', 'S', 'risk1/table'):
        c.restore_item(key)
    st = c.data.state
    assert not (st.blocks or st.s_names or st.headings)
    c.undo()
    assert 'risk1/table' in c.data.state.blocks


def test_frame_menu(tmp_path, composer, monkeypatch):
    from bridgerepair.ui import title_frame_button as fb
    c, seen = composer, []
    c.frame_btn.changed.connect(lambda: seen.append(1))
    assert not next(a for a in c.frame_btn.menu_for().actions() if a.text() == '使用公司圖框').isEnabled()
    monkeypatch.setattr(fb.QMessageBox, 'warning', lambda *a: seen.append(a[2]))
    (tmp_path / 'bad.dxf').write_text('x')
    c.frame_btn.use(tmp_path / 'bad.dxf')
    c.frame_btn.use(_frame_file(tmp_path / 'f.dxf'))
    assert len(seen) == 2 and '圖框檔' in seen[0] and tf.active(tmp_path) is not None
    acts = {a.text(): a for a in c.frame_btn.menu_for().actions()}
    assert acts['使用公司圖框'].isChecked() and not acts['顯示設計、複核簽名'].isChecked()
    acts['恢復自動對應'].trigger()
    assert tf.active(tmp_path) is None


def test_preview_and_export_use_the_sheet_frame(tmp_path):
    from bridgerepair.core import cad_export, workspace
    sheet = tmp_path / '某總表'
    folder = sheet / '01.甲橋'
    folder.mkdir(parents=True)
    tf.save_config(sheet, path=str(_frame_file(tmp_path / 'f.dxf')))
    data = workspace.load(folder)
    doc, _plan = cad_export.build_preview_dxf_doc(data, '甲橋', {}, include_location=False, include_photos=False)
    assert '某年度橋梁維修工程' in _texts(doc)
