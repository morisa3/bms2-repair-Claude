"""v8.50：剖面線讓開文字、微調尺寸線、引線端點箭頭。"""
from __future__ import annotations

import io
import json
import math

import ezdxf
import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad import _state
from bridgerepair.core.cad.hatch_gaps import _area, polygon_minus_boxes, rect_minus_boxes

from .test_v480 import BRIDGE


def _anns(**kw):
    return [DefectAnnotation(id='a', view='plan', span_index=1, x=4.05, y=5.0, width=1.2, height=6.0, target_no='No.2', **kw)]


def _build(anns, kind=sl.BLOCK_PLAN_LOWER, tip='dot', **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3)
    lay.leader_tip = tip
    tweaks = kw.pop('tweaks', {})
    lay.blocks = [sl.LayoutBlock(id='p', kind=kind, label='圖', x=8, y=10, width=24, height=30, ref=1, tweaks=tweaks, **kw)]
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    return doc, active, {e['key']: e for e in cad_export.page_elements(doc, active, 'p')}


def _inside(loops, x, y) -> bool:
    """奇偶規則：點是否會被填充。"""
    n = 0
    for p in loops:
        for (x0, y0), (x1, y1) in zip(p, [*p[1:], p[0]]):
            n += (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0)
    return n % 2 == 1


# ------------------------------------------------------------ 剖面線留白
@pytest.mark.parametrize('boxes', [
    [(2, 2, 4, 3)], [(-1, 2, 1, 3)], [(2, 2, 4, 4), (3, 3, 5, 5)], [(2, 2, 4, 4), (4, 4, 6, 6)], [(-1, 4, 11, 5)], [(0, 0, 3, 3), (7, 0, 12, 4)]])
def test_rect_minus_boxes(boxes):
    loops = rect_minus_boxes((0, 0, 10, 8), boxes)
    for i in range(40):
        for j in range(32):
            x, y = 0.13 + i * 0.25, 0.11 + j * 0.25
            want = 0 < x < 10 and 0 < y < 8 and not any(a < x < c and b < y < d for a, b, c, d in boxes)
            assert _inside(loops, x, y) == want, (x, y)
    edges = [frozenset(e) for p in loops for e in zip(p, [*p[1:], p[0]])]
    assert len(edges) == len(set(edges))                        # 沒有重複的邊


def test_slanted_member_keeps_its_outline():
    trap = [(0, 0), (4, 0), (3, 2), (0, 2)]
    loops = polygon_minus_boxes(trap, [(3, 0.5, 6, 1.5), (0.5, 0.5, 1.5, 1.0)])
    assert loops[0] == trap and len(loops) == 3 and all(_area(p) < 0 for p in loops[1:])
    assert not _inside(loops, 3.2, 1.0) and not _inside(loops, 1.0, 0.7) and _inside(loops, 2.0, 1.0) and not _inside(loops, 5.0, 1.0)


def _hatch(doc):
    spaces = [doc.modelspace(), *(b for b in doc.blocks if not b.name.startswith('*'))]
    return next(e for s in spaces for e in s if e.dxftype() == 'HATCH' and not e.dxf.solid_fill)


def test_gap_follows_the_moved_text():
    doc, active, els = _build(_anns())
    assert len(_hatch(doc).paths) == 1                          # 預設沒有文字壓在填充上
    key = next(k for k, e in els.items() if e['text'] == '600')
    cx = active.model_origin_of_page(0)[0]
    r = els[key]['rect']
    h0 = _hatch(doc).paths[0].vertices
    x0, x1 = min(v[0] for v in h0) - cx, max(v[0] for v in h0) - cx
    dx = (x0 + x1) / 2 - (r[0] + r[2]) / 2
    doc, active, moved = _build(_anns(), tweaks={key: {'dx': dx}})
    loops = [[(v[0], v[1]) for v in p.vertices] for p in _hatch(doc).paths]
    ox, oy = active.model_origin_of_page(0)
    a, b, c, d = moved[key]['rect']
    assert len(loops) == 2 and not _inside(loops, ox + (a + c) / 2, oy + (b + d) / 2)
    assert not _inside(loops, ox + a, oy + b) and _inside(loops, ox + (a + c) / 2, oy + d + 0.5)
    buf = io.StringIO()
    doc.write(buf)
    buf.seek(0)
    assert not ezdxf.read(buf).audit().errors


def test_gap_in_rotated_plan_and_small_patch_keeps_hatch():
    _doc, _a, els = _build(_anns(), rotation=90)
    key = next(k for k, e in els.items() if e['text'] == '600')
    dim = next(e for k, e in els.items() if k.startswith('dim:a:v'))
    assert dim['axis'] == 'y'                                   # 橫式：沿橋長的尺寸在上下方向移動
    doc, _a, _e = _build(_anns(), rotation=90, tweaks={key: {'dy': 1.2}})
    assert len(_hatch(doc).paths) == 2 or len(_hatch(doc).paths[0].vertices) > 4
    small = [DefectAnnotation(id='s', view='plan', span_index=1, x=4.05, y=5.0, width=0.2, height=0.2, target_no='No.1')]
    _doc, _a, els = _build(small)
    key = next(k for k in els if k.startswith('t:20#'))
    doc, _a, _e = _build(small, tweaks={key: {'dy': 0.6}})
    assert len(_hatch(doc).paths[0].vertices) <= 5              # 整塊都會挖掉時保留填充


# ------------------------------------------------------------ 尺寸線
@pytest.mark.parametrize('kw', [{}, {'rotation': 90}, {'rotation': 270}, {'rotation': 180}])
def test_defect_dims_flip_with_their_numbers(kw):
    _doc, _a, els = _build(_anns(), **kw)
    for key in [k for k in els if k.startswith('dim:a:')]:
        dx, dy, name = els[key]['flip']
        num = next(k for k, e in els.items() if e['text'] == ('120' if ':h' in key else '600'))
        _doc, _a, b = _build(_anns(), tweaks={key: {'dx': dx, 'dy': dy}}, **kw)
        old, new, t0, t1 = els[key]['rect'], b[key]['rect'], els[num]['rect'], b[num]['rect']
        i = 0 if els[key]['axis'] == 'x' else 1
        assert (dy, dx)[i] == pytest.approx(0, abs=1e-6)
        sign = 1 if name in ('右側', '上方') else -1
        assert (new[i] - old[i]) * sign > 1.0 and (t1[i] - t0[i]) * sign > 1.0
        assert ((t0[i] + t0[i + 2]) - (old[i] + old[i + 2])) * ((t1[i] + t1[i + 2]) - (new[i] + new[i + 2])) < 0   # 數字也換到線的外側
        back = b[key]['flip']
        assert back[:2] == pytest.approx((-dx, -dy), abs=1e-3) and back[2] != name


def test_flipped_dim_matches_the_drawing_area_setting():
    """拖到對側的結果，與製圖區備註視窗設「上方、右側」相同。"""
    _doc, _a, els = _build(_anns())
    tw = {k: dict(zip(('dx', 'dy'), e['flip'][:2])) for k, e in els.items() if e.get('flip')}
    _d, _a, by_tweak = _build(_anns(), tweaks=tw)
    _d, _a, by_setting = _build(_anns(dim_h_pos='above', dim_v_pos='right'))
    for text in ('120', '600'):
        a, b = (next(e['rect'] for e in x.values() if e['text'] == text) for x in (by_tweak, by_setting))
        assert a == pytest.approx(b, abs=2e-3)


def test_chain_moves_together_and_title_block_untouched():
    _doc, _a, els = _build([], kind=sl.BLOCK_SECTION)
    assert any(k.startswith('dim:h') for k in els) and any(k.startswith('dim:v') for k in els)
    _doc, _a, plan = _build([], kind=sl.BLOCK_PLAN_UPPER)
    keys = [k for k in plan if k.startswith('dim:h')]
    n = {k: sum(d.horiz for d in g) for k, g in __import__('bridgerepair.core.cad.tweaks', fromlist=['x'])._dims_of(_a.blocks[0]).items()}
    assert max(n[k] for k in keys) >= 2                         # 同一條線上的連續尺寸
    key = max(keys, key=n.get)
    _doc, _a, moved = _build([], kind=sl.BLOCK_PLAN_UPPER, tweaks={key: {'dy': -0.7}})
    assert moved[key]['rect'][1] - plan[key]['rect'][1] == pytest.approx(-0.7, abs=0.01)
    assert moved['title']['rect'] == pytest.approx(plan['title']['rect'])


def test_dim_in_scaled_block_moves_in_paper_units():
    side = [DefectAnnotation(id='s', view='side_left', span_index=1, x=3.0, y=0.4, width=1.5, height=0.5, target_no='No.3')]
    _d, _a, els = _build(side, kind=sl.BLOCK_SIDE_LEFT, custom_scale=0.5)
    key = next(k for k in els if k.startswith('dim:s:h'))
    _d, _a, b = _build(side, kind=sl.BLOCK_SIDE_LEFT, custom_scale=0.5, tweaks={key: {'dy': -1.0}})
    assert b[key]['rect'][1] - els[key]['rect'][1] == pytest.approx(-1.0, abs=0.01)


# ------------------------------------------------------------ 引線端點
def _tips(doc):
    return [e for e in doc.modelspace() if e.dxftype() == 'HATCH' and e.dxf.solid_fill and e.dxf.layer == '1']


@pytest.mark.parametrize('rotation', [0, 90])
def test_arrow_tip_points_at_the_defect(rotation):
    dot, _a, _e = _build(_anns(), rotation=rotation, tip='dot')
    arrow, _a, _e = _build(_anns(), rotation=rotation, tip='arrow')
    (d,), (a,) = _tips(dot), _tips(arrow)
    c = d.paths[0].edges[0].center
    pts = [(v[0], v[1]) for v in a.paths[0].vertices][:3]
    assert pts[0] == pytest.approx((c[0], c[1])) and all(0.3 < math.dist(pts[0], q) < 0.35 for q in pts[1:])
    mid = ((pts[1][0] + pts[2][0]) / 2, (pts[1][1] + pts[2][1]) / 2)
    lines = [(e.dxf.start, e.dxf.end) for e in arrow.modelspace() if e.dxftype() == 'LINE' and e.dxf.layer == '1']
    assert any(min(s.x, t.x) - 1e-6 <= mid[0] <= max(s.x, t.x) + 1e-6 and min(s.y, t.y) - 1e-6 <= mid[1] <= max(s.y, t.y) + 1e-6
               for s, t in lines)                               # 箭頭落在引線上


def test_single_leader_overrides_the_bridge_setting():
    doc, _a, _e = _build(_anns(leader_tip='arrow'))
    assert _state.CALLOUTS_OUT[0]['tip'] == 'arrow' and len(_tips(doc)[0].paths[0].vertices) >= 3
    ann = DefectAnnotation.from_dict(json.loads(json.dumps(_anns(leader_tip='arrow')[0].to_cad_dict())))
    assert ann.leader_tip == 'arrow' and 'leader_tip' not in _anns()[0].to_cad_dict()
    lay = sl.SheetLayoutPlan(leader_tip='arrow')
    assert sl.SheetLayoutPlan.from_dict(lay.to_dict()).leader_tip == 'arrow'
    # v11.30 預設改為箭頭：沒有設定過的舊排版用箭頭，選圓點的照存
    old = lay.to_dict()
    del old['leader_tip']
    assert sl.SheetLayoutPlan().leader_tip == sl.SheetLayoutPlan.from_dict(old).leader_tip == 'arrow'
    assert sl.SheetLayoutPlan.from_dict(sl.SheetLayoutPlan(leader_tip='dot').to_dict()).leader_tip == 'dot'


def test_composer_drag_flip_undo_and_tip():
    pytest.importorskip('PySide6.QtWidgets')
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    app = QApplication.instance() or QApplication([])
    sd = SectionDiagramWidget()
    sd.set_annotations(_anns())
    c = sd.layout_composer
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3)
    lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='圖', x=8, y=10, width=24, height=30, ref=1)]
    c.set_bridge_context(bridge_name='橋', full_width_m=9, span_length_m=20, span_count=3, photos=[], saved_plan=lay)
    c.set_cad_preview_source(data=None, excel_values=BRIDGE, annotations=sd._annotations)
    c._selected_id = 'p'
    c.set_tweaking(True)
    key = next(k for k in (e['key'] for e in c.canvas._elements) if k.startswith('dim:a:v'))
    el = c.canvas.element(key)
    dx, dy = c.canvas._clamp_element(el, 1.0, 1.0)
    assert (dx, dy) == (1.0, 0.0)                               # 垂直尺寸只能左右移
    c.canvas._shift_element(el, dx, dy)
    assert c.plan().blocks[0].tweaks == {key: {'dx': 1.0}}
    c.undo()
    assert not c.plan().blocks[0].tweaks

    c.leader_tip_box.setCurrentIndex(0)
    assert c.plan().leader_tip == 'dot' and sd.plan_canvas.overlay._leader_tip == 'dot'
    c.undo()
    assert c.plan().leader_tip == 'arrow' and c.leader_tip_box.currentIndex() == 1
    c.leader_tip_changed.emit(['a'], 'dot')
    assert sd._annotations[0].leader_tip == 'dot'
    c.undo()
    assert sd._annotations[0].leader_tip == ''
    sd.deleteLater()
    app.processEvents()
