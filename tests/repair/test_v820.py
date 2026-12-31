"""v8.20：橋面清理引線跟著文字、橫式補引線；水流方向直橫各存一組；統計表可編輯；修復示意圖圖名統一。"""
from __future__ import annotations

import json

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.flow import normalize_plan_flows, plan_flow_of
from bridgerepair.core.cad import _state
from bridgerepair.core.qty_table import build_repair_qty_rows, edited_rows, edits_of, load_edits

from .test_v480 import BRIDGE


def _clean():
    return DefectAnnotation(id='c', view='plan_upper', span_index=1, x=0.4, y=9.0, width=8.0, height=2.0, target_no='No.1', repair_type='橋面清理')


def _draw(kind, rotation=0, tweak=None, **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='圖', x=8, y=8, width=20, height=30, ref=1, rotation=rotation, **kw)]
    if tweak:
        lay.blocks[0].set_tweak('note#0', **tweak)
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[_clean()], layout_plan=lay)
    ents = []
    for e in doc.modelspace():
        ents += list(e.virtual_entities()) if e.dxftype() == 'INSERT' else [e]
    lines = [((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)) for e in ents if e.dxftype() == 'LINE' and e.dxf.layer == '1']
    text = next(e for e in cad_export.page_elements(doc, active, 'p') if e['key'] == 'note#0')
    ox, oy = active.model_origin_of_page(0)
    x0, y0, x1, y1 = text['rect']
    return lines, (x0 + ox, y0 + oy, x1 + ox, y1 + oy), text


CASES = [(sl.BLOCK_PLAN_UPPER, 0), (sl.BLOCK_PLAN_UPPER, 90), (sl.BLOCK_PLAN_UPPER, 270), (sl.BLOCK_PLAN_UPPER_ALL, 0), (sl.BLOCK_PLAN_UPPER_ALL, 90)]


@pytest.mark.parametrize('kind,rotation', CASES)
@pytest.mark.parametrize('tweak', [None, {'dx': 1.0, 'dy': -1.5}, {'dx': -0.8, 'dy': 0.7}, {'dx': 12.0}, {'dy': 14.0}])
def test_clean_leaders_always_reach_the_text(kind, rotation, tweak):
    kw = {'scale_y': 0.5} if kind == sl.BLOCK_PLAN_UPPER_ALL else {}
    lines, (x0, y0, x1, y1), _t = _draw(kind, rotation, tweak, **kw)
    assert lines
    pad = 0.6
    ends = [p for ln in lines for p in ln]
    # 至少一條引線接到文字框旁，且沒有引線從文字左右（上下）兩邊穿過去
    assert any(x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad for x, y in ends)
    for (ax, ay), (bx, by) in lines:
        across = min(ax, bx) < x0 - 0.01 and max(ax, bx) > x1 + 0.01 and y0 < ay < y1
        down = min(ay, by) < y0 - 0.01 and max(ay, by) > y1 + 0.01 and x0 < ax < x1
        assert not (across or down)


def test_full_plan_horizontal_has_two_leaders():
    lines, (x0, y0, _x1, y1), _t = _draw(sl.BLOCK_PLAN_UPPER_ALL, 90, scale_y=0.5)
    vertical = [ln for ln in lines if abs(ln[0][0] - ln[1][0]) < 1e-6]
    assert len(vertical) == 2
    assert min(max(a[1], b[1]) for a, b in vertical) < y0 and max(min(a[1], b[1]) for a, b in vertical) > y1


def test_right_leader_extends_to_short_first_line():
    """直式：文字下移到引線對準「No.1」時，右側引線延伸到 1 的旁邊。"""
    lines, (x0, _y0, x1, _y1), t = _draw(sl.BLOCK_PLAN_UPPER)
    n = t['text'].count('\n')
    lines, box, _t = _draw(sl.BLOCK_PLAN_UPPER, tweak={'dy': -(n / 2) * 0.45 * 1.67})
    right = max(lines, key=lambda ln: max(p[0] for p in ln))
    assert min(p[0] for p in right) < box[0] + 2.2 and lines[0][0][1] == pytest.approx(right[0][1])


def test_clean_text_break_and_reset_base():
    _l, _b, t = _draw(sl.BLOCK_PLAN_UPPER)
    mine = t['text'].replace(':', ':\n', 1)
    _l, _b, u = _draw(sl.BLOCK_PLAN_UPPER, tweak={'text': mine, 'base': t['text'], 'dx': 0.5})
    assert u['text'] == mine and u['base'] == t['text']


def test_detail_title_matches_other_drawings():
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='d', kind=sl.BLOCK_SECTION_DETAIL, label='', x=6, y=10, width=13, height=14),
                  sl.LayoutBlock(id='q', kind=sl.BLOCK_QTY_TABLE, label='', x=30, y=10, width=17, height=9.5)]
    doc, _a = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[], layout_plan=lay)
    titles = {e.dxf.text: (e.dxf.height, e.dxf.layer, e.dxf.color) for e in doc.modelspace().query('TEXT')
              if '修復示意圖(橫斷面)' in e.dxf.text or '數量統計表' in e.dxf.text}
    assert len(titles) == 2 and len(set(titles.values())) == 1 and next(iter(titles.values()))[1] == '2', titles


def test_flow_offset_per_direction():
    f = normalize_plan_flows({'upper@1': {'dir': 'T2B', 'offset': [0.1, 0.2]}})
    assert plan_flow_of(f, 'upper@1', horiz=True)[1] == (0.1, 0.2)          # 舊檔兩個方向共用
    f = normalize_plan_flows({'upper@1': {'dir': 'T2B', 'offset': [0.1, 0.2], 'offset_h': [0, 0]}})
    assert plan_flow_of(f, 'upper@1', horiz=True)[1] == (0, 0) and plan_flow_of(f, 'upper@1')[1] == (0.1, 0.2)


def test_upper_plan_with_flow_only_can_be_marked_and_saved():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    from bridgerepair.ui.diagram_tabs import TAB_PLAN
    app = QApplication.instance() or QApplication([])
    sd = SectionDiagramWidget()
    sd.set_annotations([], diagram_state={'plan_layer': 'upper'})
    sd.show_tab(TAB_PLAN)
    saved = []
    sd.annotations_changed.connect(lambda _a: saved.append(sd.diagram_state()))
    assert sd.plan_direction_state() is None and not sd.plan_dir_done_chk.isEnabled()
    sd.set_flow_direction('L2R')
    assert sd.plan_direction_state() == (False, False) and sd.plan_dir_done_chk.isEnabled()
    sd._on_plan_flow_dragged(0.1, 0.2)                              # 直式拖曳水流
    sd.plan_dir_btn.click()                                         # 橫式
    assert sd.plan_direction_state() == (True, False)
    sd._on_plan_flow_dragged(-0.3, 0.4)
    assert sd.plan_direction_state() == (True, True) and '#cfeed8' in sd.plan_dir_btn.styleSheet()
    state = json.loads(json.dumps(saved[-1]))
    other = SectionDiagramWidget()
    other.set_annotations([], diagram_state=state)
    other.show_tab(TAB_PLAN)
    assert other.plan_direction_state() == (True, True) and other.plan_canvas.rotation() == 90
    assert other.plan_canvas.flow_offset_rel() == (-0.3, 0.4)
    other.plan_dir_btn.click()
    assert other.plan_canvas.rotation() == 0 and other.plan_canvas.flow_offset_rel() == (0.1, 0.2)
    other.plan_dir_done_chk.click()
    assert other.plan_direction_state() == (False, True)
    sd.deleteLater()
    other.deleteLater()
    app.processEvents()


def _rows(q=1.0):
    return build_repair_qty_rows([
        DefectAnnotation(id='a', view='plan', width=q, height=1.0, method='甲工法'), DefectAnnotation(id='b', view='plan', width=2.0, height=1.0, method='乙工法')])


def test_qty_edits():
    assert edits_of(edited_rows(_rows(), [])) == [{'key': '甲工法|m²'}, {'key': '乙工法|m²'}]
    edits = load_edits(json.loads(json.dumps([
        {'key': '乙工法|m²', 'no': '一', 'name': '乙工法（含廢料清運）'}, {'key': '', 'name': '交通維持', 'qty': '1 式'},
        {'key': '甲工法|m²', 'qty': '5.00 m²', 'qty_base': '1.00 m²'}, {'key': '不存在|m', 'name': 'x'}])))
    got = edited_rows(_rows(), edits)
    assert [(r.no, r.name, r.qty) for r in got] == [('一', '乙工法（含廢料清運）', '2.00 m²'), ('2', '交通維持', '1 式'), ('3', '甲工法', '5.00 m²')]
    assert edited_rows(_rows(3.0), edits)[2].qty == '3.00 m²'          # 標註數量變了：不沿用舊數字
    assert edits_of(got) == edits[:3]
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
    lay.qty_edits = edits
    assert sl.SheetLayoutPlan.from_dict(json.loads(json.dumps(lay.to_dict()))).qty_edits == edits


def test_qty_dialog_and_drawing():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.qty_table_dialog import QtyTableDialog
    _app = QApplication.instance() or QApplication([])
    d = QtyTableDialog(_rows())
    assert d.edits() == []
    d.table.item(0, 2).setText('甲工法改')
    d.table.setCurrentCell(1, 2)
    d.btns['up'].click()
    d.btns['add'].click()
    d.table.item(2, 2).setText('交通維持')
    d.table.item(2, 3).setText('1 式')
    d.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert d.table.item(1, 1).text() == '1' and d.table.item(2, 1).text() == '2'
    e = d.edits()
    assert e == [{'key': '乙工法|m²', 'hidden': True}, {'key': '甲工法|m²', 'name': '甲工法改'}, {'key': '', 'name': '交通維持', 'qty': '1 式'}]
    again = QtyTableDialog(_rows(), e)
    assert again.edits() == e
    again.table.item(1, 2).setText('')
    assert again.table.item(1, 2).text() == '甲工法'
    again.btns['reset'].click()
    assert again.edits() == []
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id='q', kind=sl.BLOCK_QTY_TABLE, label='', x=30, y=10, width=17, height=9.5)]
    lay.qty_edits = e
    anns = [DefectAnnotation(id='a', view='plan', width=1, height=1.0, method='甲工法'), DefectAnnotation(id='b', view='plan', width=2.0, height=1.0, method='乙工法')]
    doc, _a = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    texts = {t.dxf.text for t in doc.modelspace().query('TEXT')}
    assert {'甲工法改', '交通維持', '1 式'} <= texts and '乙工法' not in texts
    assert not _state.CLEAN_NOTES
    d.deleteLater()
    again.deleteLater()


@pytest.mark.parametrize('layer', ['upper', 'lower'])
@pytest.mark.parametrize('rot', [0, 90, 270])
@pytest.mark.parametrize('flow', ['L2R', 'T2B'])
@pytest.mark.parametrize('spans', [1, 3])
def test_flow_position_same_on_canvas_and_sheet(layer, rot, flow, spans):
    """拖曳水流圖示後，出圖的箭頭中心與製圖區在橋面上的比例位置相同；沒拖曳時兩邊都在橋面上方。"""
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    from bridgerepair.core.diaphragm import DeckPlanModel
    from bridgerepair.ui.deck_plan_canvas import DeckPlanCanvas
    app = QApplication.instance() or QApplication([])
    all_ = spans > 1
    kind = {('upper', False): sl.BLOCK_PLAN_UPPER, ('lower', False): sl.BLOCK_PLAN_LOWER,
            ('upper', True): sl.BLOCK_PLAN_UPPER_ALL, ('lower', True): sl.BLOCK_PLAN_LOWER_ALL}[layer, all_]
    c = DeckPlanCanvas()
    c.resize(900, 640)
    c.set_model(DeckPlanModel(full_width_m=9.0, span_length_m=20.0))
    c.set_layer_mode(layer)
    if all_:
        c.set_full_bridge_spans([20.0] * 3)
    c.set_rotation(rot)
    c.set_flow_direction(flow)
    c.set_crossover('測試溪')
    c.show()
    app.processEvents()
    c.grab()

    def ratio():
        d = c._flow_deck
        return (c._flow_at[0] - d.left()) / d.width(), (c._flow_at[1] - d.top()) / d.height()

    def sheet(rel):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
        lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='圖', x=12, y=10, width=20, height=30, ref=1, rotation=rot, scale_y=0.5)]
        key = f'{layer}@{0 if all_ else 1}'
        doc, _a = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'crossover': '測試溪'}, scale=100, annotations=[], layout_plan=lay,
                                                  flow_plans={key: {'dir': flow, 'offset': list(rel)}})
        ents = []
        for e in doc.modelspace():
            ents += list(e.virtual_entities()) if e.dxftype() == 'INSERT' else [e]
        head = [e for e in ents if e.dxftype() == 'LWPOLYLINE' and len(e) == 3]
        assert len(head) == 1
        tip = [(p[0], p[1]) for p in head[0].get_points()][0]
        line = next(e for e in ents if e.dxftype() == 'LINE' and e.dxf.layer == '4' and min(abs(e.dxf.start.x - tip[0]) + abs(e.dxf.start.y - tip[1]),
                                                                    abs(e.dxf.end.x - tip[0]) + abs(e.dxf.end.y - tip[1])) < 1e-6)
        mid = (line.dxf.start + line.dxf.end) / 2
        # 橋面外框＝最大的矩形
        rects = [[(p[0], p[1]) for p in e.get_points()] for e in ents if e.dxftype() == 'LWPOLYLINE' and len(e) in (4, 5)]
        area = lambda r: (max(x for x, _y in r) - min(x for x, _y in r)) * (max(y for _x, y in r) - min(y for _x, y in r))
        return mid, rects, area

    u, v = ratio()
    mid, rects, area = sheet((0, 0))
    if c._flow_arrow_horizontal() or rot:
        assert v < 0 and u == pytest.approx(0.5, abs=0.02)
    start = QPointF(c._flow_rect.center())
    end = QPointF(c._flow_deck.left() + 0.3 * c._flow_deck.width(), c._flow_deck.top() + 0.35 * c._flow_deck.height()) + (start - QPointF(*c._flow_at))
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    c.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, start, start, left, left, none))
    c.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, end, end, left, left, none))
    c.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, end, end, left, Qt.MouseButton.NoButton, none))
    c.grab()
    assert ratio() == pytest.approx((0.3, 0.35), abs=0.01)
    a, _r, _f = sheet(c.flow_offset_rel())
    # 以拖到橋面兩個角落的出圖位置定出橋面範圍，再換算比例
    p0, _r, _f = sheet(c._flow_rel_at(c._flow_deck.left(), c._flow_deck.top()))
    p1, _r, _f = sheet(c._flow_rel_at(c._flow_deck.right(), c._flow_deck.bottom()))
    assert ((a.x - p0.x) / (p1.x - p0.x), (a.y - p0.y) / (p1.y - p0.y)) == pytest.approx((0.3, 0.35), abs=0.01)
    w, h = (9.0, 30.0 if all_ else 10.0) if rot == 0 else (30.0 if all_ else 10.0, 9.0)
    assert (p1.x - p0.x, p0.y - p1.y) == pytest.approx((w, h), abs=0.05)
    assert any(min(abs(x - p0.x) + abs(y - p0.y) for x, y in r) < 0.05 for r in rects)      # 左上角就是橋面外框的角
    c.deleteLater()
    app.processEvents()
