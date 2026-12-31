"""v7.30：A-0 封面（維修橋梁位置表）與 A-1 圖目錄。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import ezdxf
import pytest

from bridgerepair.core import cover_sheet as cs
from bridgerepair.core import folders
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog

V = {'length': '30', 'full_width': '9.2', 'spans': '1', 'girder_type': '預力I型梁', 'township': '古坑鄉', 'grade': '縣道', 'route': '154乙線',
     'corrosion_steel': 'C2', 'corrosion_zinc': 'C4', 'crossover': '崁頂溪', 'lon': '120.55532233', 'lat': '23.63366824',
     'landmark': '臺電古坑99桿(古坑文昌路300號)'}


@pytest.mark.parametrize('kw,want', [
    ({}, '單跨預力I型梁橋'), ({'girder_type': 'I型梁', 'girder_material': '預力混凝土'}, '單跨預力I型梁橋'),
    ({'girder_type': 'I型梁', 'girder_material': '鋼結構'}, '單跨鋼I型梁橋'), ({'girder_type': '實心板梁'}, '單跨實心板橋'),
    ({'girder_type': 'T型梁', 'spans': '2', 'distribution': '2@10.35M'}, '2@10.35M T型梁橋'),
    ({'girder_type': 'T型梁', 'spans': '3', 'distribution': '2@12.7M+1@15M'}, '2@12.7M+1@15M T型梁橋'),
    ({'spans': '4', 'distribution': ''}, '4跨預力I型梁橋')])
def test_bridge_kind(kw, want):
    assert cs.bridge_kind({**V, **kw}) == want


def test_cover_values_and_missing():
    v = cs.cover_values(V, {'竣工年': '78', '管理機關': '雲林縣政府'}, inventory_id='23123', name='崁頂橋', year=115)
    assert (v['size'], v['built'], v['corrosion'], v['township'], v['agency']) == ('橋長30M、橋寬9.2M', '78年/37年', '碳鋼C2、鋅C4', '古坑', '雲林縣政府')
    e = cs.cover_values({}, {}, name='甲橋')
    assert (e['built'], e['corrosion'], e['size'], e['kind']) == ('不詳', '暫無資料', '', '')


def _rows(n, pages=2):
    out = []
    for i in range(1, n + 1):
        v = cs.cover_values(V, {'竣工年': '78', '管理機關': '雲林縣政府'}, inventory_id='23123', name=f'橋{i}', year=115)
        out.append(cs.CoverRow(f'S/{i:02d}.橋{i}', i, pages, dict(v), {**v, 'sheet_no': i, 'pages': pages}))
    return out


def _texts(doc):
    return {e.dxf.text: e for e in doc.modelspace().query('TEXT')}


def test_layout_matches_company_sheet():
    doc, sheets = cs.draw_cover(_rows(6), cs.CoverState())
    t = _texts(doc)
    assert sheets.codes[:2] == ('A-0', 'A-1')
    # 與公司 A-0～A-6 圖檔相同的座標
    assert t['橋1'].dxf.align_point.y == pytest.approx(86.2, abs=0.05) and t['橋6'].dxf.align_point.y == pytest.approx(78.7, abs=0.05)
    assert t['橋1'].dxf.align_point.x == pytest.approx(17.44, abs=0.02)
    assert t['橋1 修復示意圖(一)'].dxf.align_point.y == pytest.approx(31.72, abs=0.05) and 'S-1a' in t and 'S-1~S-1a' not in t
    xs = [round(e.dxf.start.x, 2) for e in doc.modelspace().query('LINE[layer=="0"]') if e.dxf.start.x == e.dxf.end.x]
    assert {5.34, 7.42, 26.05, 72.46} <= set(xs)


@pytest.mark.parametrize('n', (1, 9, 14, 15, 24, 40, 70))
def test_everything_fits_without_overlap(n):
    doc, sheets = cs.draw_cover(_rows(n), cs.CoverState(pages={'rebar': False}))          # A-6 詳圖文字照公司圖檔，本來就貼著尺寸線
    seen = [e.dxf.text for e in doc.modelspace().query('TEXT')]
    assert all(seen.count(f'S-{i}') == 2 and seen.count(f'S-{i}a') == 1 for i in range(1, n + 1))
    boxes = []
    for e in doc.modelspace().query('TEXT'):
        p, h, w = e.dxf.align_point if e.dxf.hasattr('align_point') else e.dxf.insert, e.dxf.height, cs.text_w(e.dxf.text, e.dxf.height) * e.dxf.width
        x0 = p.x - w / 2 if e.dxf.halign in (1, 4) else p.x - w if e.dxf.halign == 2 else p.x
        y0 = p.y - h / 2 if e.dxf.valign == 2 or e.dxf.halign == 4 else p.y
        boxes.append((x0, y0, x0 + w, y0 + h, e.dxf.text))
    pages = [sheets.model_origin_of_page(p) for p in range(sheets.page_count)]
    for b in boxes:
        assert any(x <= b[0] and b[2] <= x + 79.4 and y <= b[1] and b[3] <= y + 55.4 for x, y in pages), b
    for e in doc.modelspace().query('TEXT[layer!="TXT"]'):                     # 不壓到標題欄
        y = e.dxf.align_point.y if e.dxf.hasattr('align_point') else e.dxf.insert.y
        base = max(p[1] for p in pages if p[1] <= y)
        assert y - e.dxf.height / 2 > base + sheets.title_bar_h_m + 0.2, e.dxf.text
    boxes.sort()
    for i, a in enumerate(boxes):
        for c in boxes[i + 1:]:
            if c[0] >= a[2]:
                break
            assert min(a[3], c[3]) - max(a[1], c[1]) <= 0.02, (a, c)
    assert (n > 14) == ('A-0a' in sheets.codes)
    if 'A-0a' in sheets.codes:
        assert '封面(二)' in seen


def _bridge(i, name, **v):
    return SimpleNamespace(sheet='斗六', book='115年', item=i, name=name, label=f'{i:02d}.{name}', inventory_id='', values={**V, **v})


def test_rows_state_and_export(tmp_path):
    f = folders.ensure(tmp_path / '03.甲橋')
    (f / folders.BASIC / '基本資料.json').write_text(json.dumps({'header': {'管理機關': '西螺鎮公所', '竣工年月': '84年4月'}, 'basic': {}}, ensure_ascii=False), encoding='utf-8')
    plan = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=1, scale=100)
    plan.page_count = 3
    sl.save_sheet_layout(f, plan)
    (f / folders.BASIC / 'export_state.json').write_text('{"options": {"sheet_no": 5}}', encoding='utf-8')
    a, b = cs.build_row(_bridge(3, '甲橋'), f), cs.build_row(_bridge(5, '乙橋'), None)
    assert (a.number_range, a.values['agency'], a.values['built'][:4], a.checked) == ('S-5~S-5b', '西螺鎮公所', '84年/', True)
    assert not b.checked and b.number_range == 'S-5' and any('S-5 重複' in w for w in cs.row_warnings([a, b]))
    b.checked = True
    cs.renumber([a, b])
    assert (a.sheet_no, b.sheet_no) == (1, 2) and '甲橋（DXF 為 S-5）' in cs.row_warnings([a, b])[0]
    a.set('route', '改過的路線')
    st = cs.CoverState()
    st.titles['dispatch'] = '第四次派工'
    cs.save_state(tmp_path, st, [a, b])
    a2 = cs.build_row(_bridge(3, '甲橋', crossover='新溪'), f)
    st2 = cs.load_state(tmp_path)
    cs.apply_state([a2], st2)
    assert (a2.values['route'], a2.values['crossover'], a2.sheet_no, st2.titles['dispatch']) == ('改過的路線', '新溪', 1, '第四次派工')
    assert a2.edited == {'route', 'sheet_no'}
    cs.save_state(tmp_path, st2, [a2])
    assert '斗六/05.乙橋' in cs.load_state(tmp_path).checked                    # 這次沒列出的橋不遺失
    path = cs.export_cover([a2], st2, tmp_path / 'out')
    assert not ezdxf.readfile(path).audit().errors
    assert '-INSERT' in (path.parent / cs.SCR_NAME).read_text(encoding='cp950')


def test_dialog(tmp_path):
    pytest.importorskip('PySide6')
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    from bridgerepair.ui import cover_sheet_dialog as mod
    rows, state = _rows(3), cs.CoverState()
    dlg = mod.CoverSheetDialog(rows, state, '斗六')
    keys = [k for k, _h in mod.COLS]
    dlg.table.item(0, keys.index('sheet_no')).setText('9')
    dlg.table.item(1, keys.index('sheet_no')).setText('abc')
    dlg.table.item(1, keys.index('route')).setText('台1線')
    assert rows[0].sheet_no == 9 and rows[1].sheet_no == 2 and dlg.table.item(1, keys.index('sheet_no')).text() == '2'
    dlg.table.item(2, 0).setCheckState(Qt.CheckState.Unchecked)
    dlg.title_edits['project'].setText('某某工程')
    dlg._accept()
    seen = _texts(ezdxf.readfile(cs.export_cover(dlg.chosen(), state, tmp_path / 'out')))
    assert {'某某工程', 'S-9', '台1線'} <= set(seen) and 'S-3' not in seen
    app.processEvents()
