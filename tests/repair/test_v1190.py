"""11.90：ST、T、M 標準圖的匯入、預覽與輸出，和圖目錄同步。"""
import re

import ezdxf
import pytest

from bridgerepair.core import cover_sheet as cs, std_sheets as ss
from tests.repair.test_v730 import _rows

COUNTY = '雲林縣'
ST = (('ST-1', '紐澤西護欄與塊狀護欄詳圖'), ('ST-2', '鋼板護欄與護欄基座詳圖'), ('ST-6', '橋墩編號牌標準圖、植筋詳圖'), ('ST-7', '角鋼伸縮縫'))


def _std_file(path, pages, *, xref=True, x=300.0):
    """仿公司標準圖檔：圖框圖塊（或外框線）、標題欄圖號圖名、內容、共用圖塊與圖框外的雜項。"""
    doc = ezdxf.new('R2018')
    m = doc.modelspace()
    doc.blocks.new('0').add_line((0, 0), (1, 1))
    doc.blocks.new('NOT').add_circle((0, 0), 1)
    for i, (code, name) in enumerate(pages):
        y = -60.0 * i
        if xref:
            m.add_blockref('0', (x, y))
        else:
            m.add_lwpolyline([(x, y + .37), (x + 78, y + .37), (x + 78, y + 54.38), (x, y + 54.38)], close=True)
        m.add_text(code, height=.55, dxfattribs={'insert': (x + 74.5, y + 2.1)})
        m.add_text(name, height=.3, dxfattribs={'insert': (x + 28, y + 1.0)})
        m.add_text(f'內容{code}', height=.6, dxfattribs={'insert': (x + 10, y + 30)})
        m.add_mtext('鋼筋植筋\\P規定詳圖ST-6', dxfattribs={'insert': (x + 20, y + 20), 'char_height': .5})
        m.add_blockref('NOT', (x + 40, y + 40))
    m.add_text('雜項', height=1, dxfattribs={'insert': (x - 60, 0)})
    doc.saveas(path)
    return path


def _texts(doc, layout=None):
    """模型空間看得到的文字與位置（含搬進圖塊的）。"""
    out = []
    for e in layout or doc.modelspace():
        for t in e.virtual_entities() if e.dxftype() == 'INSERT' else [e]:
            if t.dxftype() in ('TEXT', 'MTEXT'):
                p = t.dxf.insert
                out.append((ss._plain(t), round(p.x), round(p.y)))
    return out


@pytest.mark.parametrize('xref', (True, False))
def test_pages_are_found_by_frame_and_title(tmp_path, xref):
    f = ss.read(_std_file(tmp_path / 'a.dxf', ST, xref=xref))
    assert [(p.code, p.name) for p in f.pages] == list(ST) and f.kinds == ['ST'] and not f.fixed
    assert {len(p.handles) for p in f.pages} == {3} and f.pages[0].blocks == ('NOT',)


def test_unreadable_or_unknown_files_are_rejected(tmp_path):
    (tmp_path / 'x.dxf').write_text('不是圖檔', encoding='utf-8')
    ezdxf.new().saveas(tmp_path / 'y.dxf')
    for n in ('x.dxf', 'y.dxf', 'z.dxf'):
        with pytest.raises(ss.StdError):
            ss.import_file(tmp_path / n, COUNTY)
    assert ss.stored(COUNTY) == []


def test_export_follows_catalogue_and_moves_up(tmp_path):
    ss.import_file(_std_file(tmp_path / 'a.dxf', ST), COUNTY)
    st = cs.CoverState(marks={n: n in ('ST-1', 'ST-6', 'ST-7') for n, _t in cs._entries(cs.CoverState().catalog['ST'])})
    (path, n), = ss.export(COUNTY, st, _rows(1), tmp_path / 'out')
    assert n == 3 and path.name == '標準圖_ST.dxf'
    doc = ezdxf.readfile(path)
    a = doc.audit()
    assert not a.errors and not a.fixes
    t = _texts(doc)
    # ST-2 不出：ST-6 補到第 2 格並改成 ST-2，ST-7 補到第 3 格
    assert {(s, y) for s, _x, y in t if s.startswith('內容')} == {('內容ST-1', 30), ('內容ST-6', -30), ('內容ST-7', -90)}
    assert {s for s, _x, _y in t if s.startswith('ST-')} == {'ST-1', 'ST-2', 'ST-3'}
    names = dict(cs._entries(st.catalog['ST']))
    assert {names['ST-1'], names['ST-6'], names['ST-7']} <= {s for s, *_ in t} and '角鋼伸縮縫' not in {s for s, *_ in t}
    assert all('詳圖ST-2' in s for s, *_ in t if '植筋\n' in s) and '雜項' not in {s for s, *_ in t}
    assert '0' not in doc.blocks                                # 圖框外部參考不帶回範本


def test_script_clears_every_original_frame(tmp_path):
    ss.import_file(_std_file(tmp_path / 'a.dxf', ST), COUNTY)
    st = cs.CoverState(marks={n: n == 'ST-7' for n, _t in cs._entries(cs.CoverState().catalog['ST'])})
    ss.export(COUNTY, st, _rows(1), tmp_path / 'out')
    text = (tmp_path / 'out' / '載入標準圖_ST.scr').read_bytes().decode('cp950')
    assert text.count('"_.ZOOM"') == 4                          # 四個圖框都清除，空出來的也是
    assert text.index('BMS`-標準圖ST-*') < text.index('_.ZOOM') < text.index('-INSERT')
    blocks = [ln for ln in text.splitlines() if '`*U*' in ln]
    assert len(blocks) == 4 and all('NOT' in ln and '簽名稿' in ln and ',0,' not in ln for ln in blocks)
    assert all(ln.count('(') == ln.count(')') for ln in text.splitlines() if ln.startswith('(progn (setq bms_'))
    assert re.search(r'-INSERT\r\n"BMS-標準圖ST-\d+=.*標準圖_ST\.dxf"\r\n0,0', text)


def test_drawings_with_ole_stay_in_place(tmp_path):
    f = ss.read(_std_file(tmp_path / 'm.dxf', [(f'M-{i}', 'x') for i in (1, 2, 3)]))
    f.pages[2].ole = 1
    st = cs.CoverState(marks={'M-1': False})
    puts = ss.plan(f, st, _rows(1))
    assert [(p.code, p.y) for p in puts if p.code] == [('M-1', -60), ('M-2', -120)]
    lines = ss._script(f, puts, tmp_path / 'o.dxf')
    assert sum('INSERT,OLE2FRAME' in ln for ln in lines) == 1


def test_differences_from_catalogue_are_reported(tmp_path):
    ss.import_file(_std_file(tmp_path / 'a.dxf', [*ST, ('ST-7', '另一張'), ('ST-99', '新圖')]), COUNTY)
    st = cs.CoverState(marks={'ST-6': False})
    assert ss.warnings(ss.load(COUNTY, ready=True), st, _rows(1)) == []         # 還沒讀圖檔時不提醒
    out = '\n'.join(ss.warnings(ss.load(COUNTY), st, _rows(1)))
    for s in ('兩張 ST-7', 'ST-99「新圖」不在圖目錄', 'ST-1 圖內引用 ST-6', 'ST-7 圖名不同', '檔內沒有：ST-3'):
        assert s in out, s


def test_import_replaces_same_kind_and_keeps_images(tmp_path):
    from PIL import Image
    p = _std_file(tmp_path / 'a.dxf', ST)
    doc = ezdxf.readfile(p)
    Image.new('RGB', (40, 20), 'red').save(tmp_path / 'logo.png')
    doc.modelspace().add_image(doc.add_image_def(r'T:\某處\logo.png', (40, 20)), (310, 10), (4, 2))
    doc.saveas(p)
    ss.import_file(p, COUNTY)
    ss.import_file(_std_file(tmp_path / 'b.dxf', [('T-1', 't'), ('M-1', 'm')]), COUNTY)
    ss.import_file(p, COUNTY)
    assert sorted(q.name for q in ss.stored(COUNTY)) == ['ST.dxf', 'T_M.dxf'] and [f.kinds for f in ss.load(COUNTY)] == [['ST'], ['T', 'M']]
    (tmp_path / 'logo.png').unlink()
    (path, _n), _tm = ss.export(COUNTY, cs.CoverState(), _rows(1), tmp_path / 'out')
    assert (tmp_path / 'out' / 'images' / 'BMS-標準圖_logo.png').is_file()
    assert [d.dxf.filename for d in ss._image_defs(ezdxf.readfile(path))] == [r'images\BMS-標準圖_logo.png']


def test_preview_leaves_source_unchanged(tmp_path):
    ss.import_file(_std_file(tmp_path / 'a.dxf', ST), COUNTY)
    f, st = ss.load(COUNTY)[0], cs.CoverState(marks={'ST-2': False})
    before = _texts(f.doc)
    put = next(p for p in ss.plan(f, st, _rows(1)) if p.page.code == 'ST-6')
    v = ss.Preview(f, put, st, _rows(1), None)
    shown = {ss._plain(e) for h in v.handles if (e := f.doc.entitydb[h]).dxftype() in ('TEXT', 'MTEXT')}
    assert put.code == 'ST-5' and {'ST-5', '內容ST-6', '鋼筋植筋\n規定詳圖ST-5'} <= shown and 'ST-6' not in shown
    v.close()
    assert _texts(f.doc) == before


def test_composer_previews_and_exports_standard_sheets(tmp_path, monkeypatch):
    pytest.importorskip('PySide6')
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.cover_composer import PAGE_ROLE, CoverComposer, CoverSource
    app = QApplication.instance() or QApplication([])
    c, rows = CoverComposer(), _rows(2)
    c.source = lambda: CoverSource(rows, cs.load_state(tmp_path), tmp_path, tmp_path / 'out' / '封面', '測試')
    c.resize(1300, 800)
    c.show()
    app.processEvents()

    def item(code):
        return next(i for i in map(c.std_list.item, range(c.std_list.count())) if i.data(PAGE_ROLE)[1] == code)
    assert not c.std_export_btn.isEnabled()
    c.show_std('ST-1')
    assert c.canvas.scene is None and '尚未匯入' in c.canvas.message
    assert c.import_std_files([str(_std_file(tmp_path / 'a.dxf', ST))]) == ['ST'] and c.std_export_btn.isEnabled()
    assert c.canvas.scene is not None and c.canvas.sheets.codes == ('ST-1',) and '圖名不同' in c.warn_lbl.text()
    c._on_std_clicked(item('ST-6'))
    assert c.canvas.sheets.codes == ('ST-6',) and c.page_image(400).width() == 400
    item('ST-2').setCheckState(Qt.CheckState.Unchecked)         # 取消前面的圖：預覽的圖號跟著遞補
    c._on_std_clicked(item('ST-2'))                             # 點勾選框不切換預覽
    app.processEvents()
    assert c.canvas.sheets.codes == ('ST-5',)
    c._on_std_clicked(item('ST-3'))
    assert c.canvas.scene is None and '沒有這張圖' in c.canvas.message
    c._on_page_clicked(None)
    assert c.canvas.sheets is c._sheets
    (path, n), = c.export_std()
    assert n == 3 and path.parent == tmp_path / 'out' / '標準圖'
    c.close()
