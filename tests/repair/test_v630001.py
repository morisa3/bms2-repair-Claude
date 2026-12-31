"""v6.30.001：橫式平面圖的引線接到「No.x」旁；同一則說明分散在橋面兩側時，引線走橋端外側、不直穿橋面。"""
from __future__ import annotations

import pytest

from . import test_v480 as t
from .test_v480 import BRIDGE

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.leader_layout import leader_route, trunk_x


def _edges(leader_h=None):
    return [DefectAnnotation(id=i, view='plan', span_index=3, x=x, y=1.0, width=0.4, height=18.0, target_no='No.2',
                             component_code=c, leader_h=dict(leader_h or {})) for i, x, c in (('l', 0.0, 'S3-L'), ('r', 8.6, 'S3-R'))]


def _dxf(anns, rot):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    lay.blocks = [sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='S3', x=10, y=14, width=25.6, height=25.8, ref=3, rotation=rot)]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    msp = doc.modelspace()
    body = next(e for e in msp.query('INSERT') if 'PLAN_LOWER' in e.dxf.name).dxf.insert
    text = next(e for e in msp.query('MTEXT') if e.plain_text().startswith('No.2'))
    lines = [(e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y) for e in msp.query('LINE') if e.dxf.layer == '1']
    return body, text, lines


def _touches_title(text, lines):
    """有水平線端點落在「No.2」那一行的左側或右側旁。"""
    x, y = text.dxf.insert.x, text.dxf.insert.y - text.dxf.char_height / 2.0
    return any(abs(y1 - y) < 0.05 and abs(y2 - y) < 0.05 and any(-0.3 < e - x < 0 or 0.8 < e - x < 2.5 for e in (x1, x2))
               for x1, y1, x2, y2 in lines)


@pytest.mark.parametrize('rot', (90, 270))
@pytest.mark.parametrize('pos', ({}, {'side': 'top', 'dx': 12.0, 'dy': 3.0}, {'side': 'top', 'dx': -9.0, 'dy': 2.0},
                                 {'side': 'bottom', 'dx': 0.0, 'dy': -5.0}, {'side': 'right', 'dx': 1.0, 'dy': 1.0}))
def test_dxf_leader_meets_title_and_goes_around_deck(rot, pos):
    body, text, lines = _dxf(_edges(pos), rot)
    assert _touches_title(text, lines)
    crossing = [ln for ln in lines if abs(ln[0] - ln[2]) < 1e-6 and abs(ln[0] - body.x) < 10.0
                and min(ln[1], ln[3]) < body.y - 2 and max(ln[1], ln[3]) > body.y + 2]
    assert not crossing


@pytest.mark.parametrize('rot', (90, 270))
def test_dxf_single_defect_leader_meets_title(rot):
    _body, text, lines = _dxf(_edges({'side': 'top', 'dx': -3.0, 'dy': 4.0})[:1], rot)     # 文字在缺失正上方
    assert _touches_title(text, lines)


def test_route_and_trunk_rules():
    assert trunk_x([0, 9], 10, 20, 1) == 21 and trunk_x([4, 6], 10, 20, 1) is None and trunk_x([5], 10, 20, 1) is None
    assert leader_route([1, 3], 5, 4, 1, 0, 9, 0.5, 0.2) == (9, [(1, 9, 4.8, 9)])                  # 文字在右
    assert leader_route([12], 5, 4, 1, 0, 9, 0.5, 0.2) == (9, [(6.2, 9, 12, 9)])                   # 文字在左
    y, segs = leader_route([6], 5, 4, 1, 0, 9, 0.5, 0.2)                                           # 正上方：繞到左側
    assert y == 0 and segs == [(4.5, 0, 6, 0), (4.5, 0, 4.5, 9), (4.5, 9, 4.8, 9)]
