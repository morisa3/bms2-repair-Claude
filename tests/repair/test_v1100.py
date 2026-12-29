"""v11.00：橋名柱旁可無立柱（橫柱直接接橋名柱）；基本資料的護欄側視圖。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from bridgerepair.core import open_railing as rail, repair_list
from bridgerepair.core.section import RAILING_OPEN_OLD

from .samples import make_list
from .test_v1080 import BASIC, BRIDGE, _side_lines

NAME = BASIC + '；橋名柱=60x105'
OPEN = NAME + '；端柱=無立柱'


def _posts(text, ends, span=1):
    d, issues = rail.parse(text)
    assert d is not None, issues
    return rail.elevation(d, 0.85, 10.0, span, ends=ends).posts


@pytest.mark.parametrize('ends', [(True, True), (True, False), (False, True), (False, False)])
def test_rail_meets_name_pillar_without_post(ends):
    posts = _posts(OPEN, ends)
    clear = [b[0] - a[2] for a, b in zip(posts, posts[1:])]
    left, right = posts[0][0], 10.0 - posts[-1][2]
    assert len(posts) == 8 and max(clear) == pytest.approx(min(clear))
    assert left == pytest.approx(clear[0] if ends[0] else 0.0) and right == pytest.approx(clear[0] if ends[1] else 0.0)


def test_end_post_setting_needs_name_pillar():
    assert _posts(NAME, (True, True))[0][0] == 0.0                              # 預設仍有立柱
    assert rail.parse(BASIC + '；端柱=無立柱')[0].no_end_post is False             # 沒有橋名柱時不適用
    one = _posts(OPEN.replace('數=8', '數=1'), (True, True))
    assert one[0][0] == pytest.approx(4.85)
    assert _posts(OPEN.replace('數=8', '數=1'), (True, False))[0][2] == pytest.approx(10.0)


def test_dxf_only_changes_abutment_end():
    a, b = ({**BRIDGE, 'railing_detail': t} for t in (NAME, OPEN))
    # 第 1 跨只有 A1 端是橋名柱：多一段橫柱（兩道、上下緣共 4 線）與端線 2 條
    assert _side_lines(b)[0] - _side_lines(a)[0] == 4 + 2


def _panel(tmp_path):
    from bridgerepair.ui.overview_panel import OverviewPanel
    app = QApplication.instance() or QApplication([])
    path = tmp_path / '總表.xlsx'
    make_list(path)
    bridges, sheets = repair_list.read_workbook(path)
    panel = OverviewPanel()
    panel._keep = app
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    for k in ('spans', 'length', 'distribution', 'full_width', 'width_min', 'girder_count', 'girder_height', 'girder_width', 'deck', 'railing', 'railing_type'):
        panel._set_text_of_key(k, BRIDGE[k])
    panel._refresh_section_view()
    return panel


def test_basic_preview_shows_railing_side_view(tmp_path, monkeypatch):
    panel = _panel(tmp_path)
    bp = panel.basic_preview
    panel._rail_editor.apply_text(OPEN)
    assert bp.tabs.currentIndex() == bp.TAB_RAIL and bp.tabs.tabText(bp.TAB_RAIL).endswith('護欄側視圖')
    assert [bp.rail_span_box.itemData(i) for i in range(bp.rail_span_box.count())] == [1, 2, 0] and not bp.rail_span_box.isHidden()
    seen, orig = [], rail.elevation
    monkeypatch.setattr(rail, 'elevation', lambda d, h, n, i=1, inner=False, ends=(False, False): seen.append((i, inner, ends)) or orig(d, h, n, i, inner, ends))

    def draw():
        seen.clear()
        for c in (bp.rail_outer_canvas, bp.rail_inner_canvas):
            img = QImage(700, 300, QImage.Format.Format_RGB32)
            p = QPainter(img)
            c.render_to(p, QRect(0, 0, 700, 300))
            p.end()
        return list(seen)
    assert draw() == [(1, False, (False, True)), (1, True, (True, False))]       # 外側 A1 在右、內側 A1 在左
    bp.rail_span_box.setCurrentIndex(2)
    full = draw()
    assert [i for i, _n, _e in full] == [2, 1, 1, 2] and [e for _i, _n, e in full] == [(True, False), (False, True)] * 2
    bp.show_tab(bp.TAB_SECTION)
    assert bp.rail_span_box.isHidden()


def test_railing_tab_works_for_other_types(tmp_path):
    panel = _panel(tmp_path)
    for t in ('紐澤西護欄(Type-A)', '穿透式雙管護欄', RAILING_OPEN_OLD):
        panel._by_key['railing_type'].setCurrentText(t)
        panel.basic_preview.show_tab(panel.basic_preview.TAB_RAIL)
        assert not panel.basic_preview.rail_outer_canvas.grab().isNull() and not panel.basic_preview.rail_inner_canvas.grab().isNull()


def test_editor_round_trip():
    from bridgerepair.ui.railing_editor import RailingEditor
    app = QApplication.instance() or QApplication([])
    e = RailingEditor()
    e.set_text(OPEN)
    assert app is not None and e.end_box.isEnabled() and rail.read_fields(e.text()) == rail.read_fields(OPEN)
    e.edits['橋名柱'].setText('')
    assert not e.end_box.isEnabled() and '端柱' not in e.text()
