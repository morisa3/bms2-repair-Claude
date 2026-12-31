"""v6.50：引線可單獨拖曳（主橫線、橋端垂直線、接回線、缺失落點），說明文字不動；DXF 同步。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from .test_v480 import BRIDGE, sd  # noqa: F401
from .test_v570 import _anns, _open
from .test_v630001 import _dxf, _edges

from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.leader_layout import manual_route


def _seg(w, kind, key):
    return next(s for s in w.plan_canvas.overlay._leader_segs if s[0] == kind and s[5][0].id == key)


def _free_point(w, seg):
    """線段上不壓到缺失與文字的點。"""
    ov = w.plan_canvas.overlay
    for i in range(1, 40):
        p = QPointF(QPointF(seg[1] + (seg[3] - seg[1]) * i / 40.0, seg[2] + (seg[4] - seg[2]) * i / 40.0).toPoint())       # 實際按下的是整數像素
        if ov._hit_test(p)[0] is None and not any(r.contains(p) for r, _g in ov._callout_rects) and (ov._hit_leader(p) or [None])[0] == seg[0]:
            return p.toPoint()
    raise AssertionError('找不到可拖的位置')


def _pull(w, kind, key, dx, dy):
    c, p = w.plan_canvas, _free_point(w, _seg(w, kind, key))
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=p)
    for f in (0.5, 1.0):
        QTest.mouseMove(c, p + QPointF(dx * f, dy * f).toPoint())
        c.grab()
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=p + QPointF(dx, dy).toPoint())
    c.grab()


def _texts(w):
    return {g[0].id: (round(r.x()), round(r.y())) for r, g in w.plan_canvas.overlay._callout_rects}


def test_drag_rail_and_branch_keeps_text(sd):  # noqa: F811
    anns = _anns()
    _open(sd, anns)
    texts, y0 = _texts(sd), _seg(sd, 'rail', 'c')[2]
    _pull(sd, 'rail', 'c', 0, 40)
    assert _texts(sd) == texts
    assert _seg(sd, 'rail', 'c')[2] == pytest.approx(y0 + 40, abs=1.5) and _seg(sd, 'jog', 'c')[4] == pytest.approx(y0, abs=1.5)
    x0 = _seg(sd, 'jog', 'c')[1]
    _pull(sd, 'jog', 'c', -9, 0)
    assert _seg(sd, 'jog', 'c')[1] == pytest.approx(x0 - 9, abs=1.5) and _texts(sd) == texts
    b0 = _seg(sd, 'branch', 'b')
    _pull(sd, 'branch', 'b', 500, 0)                                          # 落點最多到缺失邊緣
    assert anns[1].leader_line == {'u': 1.0} and _seg(sd, 'branch', 'b')[1] > b0[1] and _texts(sd) == texts
    # 直式調整不影響橫式；連點兩下恢復自動
    assert set(anns[2].leader_line) == {'v_rail', 'v_jog'}
    QTest.mouseDClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=_free_point(sd, _seg(sd, 'rail', 'c')))
    sd.plan_canvas.grab()
    assert anns[2].leader_line == {} and _seg(sd, 'rail', 'c')[2] == pytest.approx(y0, abs=1.5)


def test_drag_trunk_in_horizontal(sd):  # noqa: F811
    from bridgerepair.core.leader_layout import set_leader_pos
    anns = _edges()
    for a in anns:
        set_leader_pos(a, True, 'top', 2.0, 2.0)
    _open(sd, anns)
    sd.plan_dir_btn.click()
    sd.plan_canvas.grab()
    texts, x0 = _texts(sd), _seg(sd, 'trunk', 'l')[1]
    _pull(sd, 'trunk', 'l', 25, 0)
    assert _seg(sd, 'trunk', 'l')[1] == pytest.approx(x0 + 25, abs=1.5) and _texts(sd) == texts
    assert all('h_trunk' in a.leader_line for a in anns)


def test_saved_only_when_adjusted():
    a = DefectAnnotation(id='a', view='plan', span_index=1, x=1, y=1, width=1, height=1)
    assert 'leader_line' not in a.to_cad_dict()                               # 舊圖不會被判為需重新匯出
    a.leader_line = {'v_rail': 1.25, 'u': 0.2}
    assert DefectAnnotation.from_dict(a.to_cad_dict()).leader_line == a.leader_line
    assert DefectAnnotation.from_dict({**a.to_cad_dict(), 'leader_line': {'u': 9, 'x': 1, 'h_jog': 'q'}}).leader_line == {'u': 1.0}


@pytest.mark.parametrize('rot', (0, 90, 270))
def test_dxf_follows_manual_leader(rot):
    def run(line):
        anns = _edges({'side': 'top', 'dx': 2.0, 'dy': 3.0})[:1]
        anns[0].leader_line = line
        return _dxf_text(anns, rot)
    base_t, base_l = run({})
    text, lines = run({'v_rail': -4.0, 'h_rail': -4.0, 'u': 0.0, 'w': 0.0})
    assert text == base_t and lines != base_l                                 # 文字不動、引線改變
    horiz = [y1 for _x1, y1, _x2, y2 in lines if abs(y1 - y2) < 1e-6]
    assert any(y < min(b[1] for b in base_l if abs(b[1] - b[3]) < 1e-6) - 0.5 for y in horiz)


def _dxf_text(anns, rot):
    if rot:
        _b, text, lines = _dxf(anns, rot)
    else:
        from bridgerepair.core import cad_export, sheet_layout as sl
        from bridgerepair.core import layout_catalog
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
        lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='S3', x=10, y=14, ref=3)]
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
        msp = doc.modelspace()
        text = next(e for e in msp.query('MTEXT') if e.plain_text().startswith('No.2'))
        lines = [(e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y) for e in msp.query('LINE') if e.dxf.layer == '1']
    return (round(text.dxf.insert.x, 3), round(text.dxf.insert.y, 3)), sorted(tuple(round(v, 3) for v in ln) for ln in lines)


@pytest.mark.parametrize('rot', (90, 270))
def test_dxf_trunk_moves(rot):
    def trunk(line):
        anns = _edges({'side': 'top', 'dx': 2.0, 'dy': 3.0})
        for a in anns:
            a.leader_line = dict(line)
        text, lines = _dxf_text(anns, rot)
        return text, max((ln for ln in lines if abs(ln[0] - ln[2]) < 1e-6), key=lambda ln: abs(ln[3] - ln[1]))[0]
    (t0, x0), (t1, x1) = trunk({}), trunk({'h_trunk': 3.2})
    assert t0 == t1 and x1 - x0 == pytest.approx(2.0, abs=0.01)


def test_manual_route_shapes():
    assert manual_route([1, 3], 5, 6, 4, 1, 9, 0.5, 0.2, 0.3) == (5, [('rail', 1, 5, 5.5, 5), ('jog', 5.5, 5, 5.5, 9), ('stub', 5.5, 9, 5.8, 9)])
    assert manual_route([1, 3], 9.2, 6, 4, 1, 9, 0.5, 0.2, 0.3) == (9, [('rail', 1, 9, 5.8, 9)])      # 靠近 No.x 那一行：拉平
    y, segs = manual_route([12], 5, 6, 4, 1, 9, 0.5, 0.2, 0.3)                # 文字在左：由右緣外側繞回
    assert y == 5 and segs[1][:2] == ('jog', 10.5) and segs[2] == ('stub', 10.5, 9, 7.2, 9)
