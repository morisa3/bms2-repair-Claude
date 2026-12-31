"""v10.80：舊式穿透式護欄依細部參數畫出基座、立柱、橫柱與橋名柱。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from bridgerepair.core import cad_export, open_railing as rail, repair_list
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.section import RAILING_OPEN_OLD, compute_section_model

from .samples import make_list

BASIC = '基座=25；立柱數=8；立柱寬=30；橫柱高=24/18'
BRIDGE = {'spans': '2', 'length': '20', 'distribution': '2@10', 'full_width': '6', 'width_min': '5.2', 'girder_type': 'T型梁', 'girder_count': '3',
          'girder_height': '0.8', 'girder_width': '0.35', 'cantilever_width': '0.7', 'deck': '0.2', 'railing': '0.85', 'railing_type': RAILING_OPEN_OLD}


def _d(text=BASIC):
    d, issues = rail.parse(text)
    assert d is not None, issues
    return d


def test_parse_required_optional_and_errors():
    d = _d('基座：25cm；立柱數：８，１０；立柱寬＝30；橫柱高=24／18；橋名柱=60×105；前後=橫柱在前；偏心=靠外')
    assert (d.base, d.posts, d.post_w, d.top, d.low) == (0.25, (8, 10), 0.30, 0.24, 0.18)
    assert (d.name_w, d.name_h, d.rail_front, d.offset) == (0.60, 1.05, True, rail.OUT)
    assert [d.posts_of(i) for i in (1, 2, 3)] == [8, 10, 10]
    assert (_d('基座=0；立柱數=5；立柱寬=30；橫柱高=20').top, _d('基座=0；立柱數=5；立柱寬=30；橫柱高=20').low) == (0.2, 0.2)
    assert rail.parse('')[0] is None and '橫柱高' in rail.parse('基座=25；立柱數=8；立柱寬=30')[1][0]
    for bad in ('立柱數=0', '立柱數=8.5', '立柱數=八', '立柱數=9999', '立柱寬=0', '橫柱高=1/2/3', '橋名柱=60', '凸出=-5'):
        assert rail.parse(rail.write_fields({**rail.read_fields(BASIC), **rail.read_fields(bad)}))[0] is None, bad


def test_elevation_openings_equal_and_posts_even():
    e = rail.elevation(_d(BASIC + '；凸出=8'), 0.85, 10.0)
    low, top = e.rails
    assert top[3] == pytest.approx(0.85) and e.posts[0][3] == pytest.approx(0.93)
    assert low[1] - 0.25 == pytest.approx(top[1] - low[3])                   # 上下開口等高
    assert e.posts[0][0] == 0 and e.posts[-1][2] == pytest.approx(10.0)
    gaps = [b[0] - a[0] for a, b in zip(e.posts, e.posts[1:])]
    assert max(gaps) == pytest.approx(min(gaps))
    assert rail.elevation(_d('基座=0；立柱數=5；立柱寬=30；橫柱高=20'), 0.85, 10.0).base is None
    crowded = rail.elevation(_d('基座=80；立柱數=60；立柱寬=30；橫柱高=40'), 0.85, 10.0)
    assert crowded.rails[0][1] > crowded.base[3] and crowded.posts[0][2] < crowded.posts[1][0]


def _inside(seg, r):
    x, y = (seg[0] + seg[2]) / 2, (seg[1] + seg[3]) / 2
    return r[0] + 1e-6 < x < r[2] - 1e-6 and r[1] + 1e-6 < y < r[3] - 1e-6


@pytest.mark.parametrize('front', rail.FRONTS)
def test_hidden_lines_not_drawn(front):
    e = rail.elevation(_d(f'{BASIC}；凸出=8；前後={front}'), 0.85, 10.0)
    cover = e.rails if front == rail.RAIL_FRONT else e.posts
    assert e.lines() and not any(_inside(s, r) for s in e.lines() for r in cover)


def test_section_offset_and_width():
    for off, x in ((rail.OUT, 0.0), (rail.MID, 0.044), (rail.IN, 0.088)):
        parts = rail.section_parts(_d(f'{BASIC}；偏心={off}'), 0.4, 0.85)
        assert [k for k, _r in parts] == ['base', 'post', 'rail', 'rail'] and parts[1][1][0] == pytest.approx(x)
        assert all(-1e-9 <= r[0] and r[2] <= 0.4 + 1e-9 for _k, r in parts)


def _side_lines(values, span=1):
    lay = layout_catalog.build_default_layout(full_width_m=6, span_length_m=10, span_count=2, scale=100)
    for b in lay.blocks:
        b.visible, b.page = b.kind == sl.BLOCK_SIDE_LEFT, 0
        if b.kind == sl.BLOCK_SIDE_LEFT:
            b.ref = span
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', values, layout_plan=lay)
    return len(doc.modelspace().query('LINE')), len(doc.modelspace().query('LWPOLYLINE'))


def test_dxf_side_view_posts_and_name_pillar():
    plain = _side_lines(BRIDGE)
    a = _side_lines({**BRIDGE, 'railing_detail': BASIC})
    b = _side_lines({**BRIDGE, 'railing_detail': BASIC.replace('數=8', '數=8,10')}, span=2)
    named = _side_lines({**BRIDGE, 'railing_detail': BASIC + '；橋名柱=60x105'})
    assert a[0] > plain[0] and named[0] == a[0]
    assert b[0] - _side_lines({**BRIDGE, 'railing_detail': BASIC}, span=2)[0] == 2 * (3 + 4)      # 多兩支立柱、兩格橫柱
    assert named[1] - a[1] == 1                                      # 第 1 跨只有橋台端有橋名柱
    assert _side_lines({**BRIDGE, 'railing_detail': '基座=25'}) == plain                      # 沒填齊仍畫整塊


def test_other_railing_types_ignore_detail():
    assert compute_section_model({**BRIDGE, 'railing_detail': BASIC}).open_railing is not None
    assert compute_section_model({**BRIDGE, 'railing_type': '塊狀護欄(連續式)', 'railing_detail': BASIC}).open_railing is None


def test_full_bridge_side_view_draws_each_span(monkeypatch):
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.ui.side_view_canvas import SideElevationCanvas
    app = QApplication.instance() or QApplication([])
    sec = compute_section_model({**BRIDGE, 'railing_detail': BASIC.replace('數=8', '數=8,10')})
    c = SideElevationCanvas()
    c.set_models(sec, compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[20.0]))
    c.set_full_bridge_spans([10.0, 10.0])
    seen, orig = [], rail.elevation
    monkeypatch.setattr(rail, 'elevation', lambda d, h, n, i=1, *rest: seen.append((i, round(n, 1))) or orig(d, h, n, i, *rest))
    img = QImage(900, 480, QImage.Format.Format_RGB32)
    p = QPainter(img)
    c.render_to(p, QRect(0, 0, 900, 480))
    p.end()
    assert app is not None and sorted(i for i, _n in seen) == [1, 2] and all(n < 10.5 for _i, n in seen)


def test_form_saves_reloads_and_copies(tmp_path):
    from bridgerepair.ui.overview_form import _RAIL_GROUP
    from bridgerepair.ui.overview_panel import OverviewPanel
    app = QApplication.instance() or QApplication([])
    path = tmp_path / '總表.xlsx'
    make_list(path)
    bridges, sheets = repair_list.read_workbook(path)
    panel = OverviewPanel()
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    box = panel._group_boxes[_RAIL_GROUP]
    assert box.isHidden()
    panel._by_key['railing_type'].setCurrentText(RAILING_OPEN_OLD)
    assert not box.isHidden()
    for k, v in (('基座', '25'), ('立柱數', '8'), ('立柱寬', '30'), ('橫柱高', '24/18')):
        assert panel._section_model.open_railing is None
        panel._rail_editor.edits[k].setText(v)
    assert panel._section_model.open_railing.posts == (8,) and panel._dirty
    got = []
    panel.save_edits_requested.connect(lambda b, e: got.append(e))
    panel._save_edits()
    assert rail.read_fields(got[0]['railing_detail']) == rail.read_fields(BASIC)
    repair_list.save_manual_edits(path, bridges[0], got[0])
    bridges, sheets = repair_list.read_workbook(path)
    assert bridges[0].values['railing_detail'] == got[0]['railing_detail']

    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    assert panel._rail_editor.edits['橫柱高'].text() == '24/18' and not panel._dirty
    panel._rail_editor.edits['立柱數'].setText('9')
    panel._revert_edits()
    assert panel._rail_editor.edits['立柱數'].text() == '8' and not panel._dirty

    panel.show_bridge_detail(bridges[1], None)                      # 同工作表的另一座橋
    panel._by_key['railing_type'].setCurrentText(RAILING_OPEN_OLD)
    others = panel._rail_editor.other_bridges()
    assert [n for n, _t in others] == [bridges[0].name] and panel._rail_editor.text() == ''
    panel._rail_editor.apply_text(others[0][1])
    assert panel._section_model.open_railing.posts == (8,)
    panel._by_key['railing_type'].setCurrentText('塊狀護欄(連續式)')
    assert app is not None and panel._group_boxes[_RAIL_GROUP].isHidden()
