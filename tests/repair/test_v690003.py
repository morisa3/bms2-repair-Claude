"""v6.90.003：橫式平面圖的圖塊外框依實際橋面與上方說明文字計算，不因右側說明預留寬度而往上多出一大塊。"""
from __future__ import annotations

import pytest

from .test_v480 import BRIDGE
from .test_v630001 import _edges

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog


def _block(rot, pos, **kw):
    w, h = layout_catalog.block_size_for(sl.BLOCK_PLAN_LOWER, k=1.0, full_width_m=9, span_length_m=20, callout_kinds=(sl.BLOCK_PLAN_LOWER,))
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    b = sl.LayoutBlock(id='p', kind=sl.BLOCK_PLAN_LOWER, label='S3', x=10, y=14, width=w, height=h, ref=3, rotation=rot, **kw)
    lay.blocks = [b]
    before = b.effective_size()
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=_edges(pos), layout_plan=lay)
    text = next(e for e in doc.modelspace().query('MTEXT') if e.plain_text().startswith('No.2')).dxf.insert
    return b, before, text


@pytest.mark.parametrize('rot', (90, 270))
def test_text_beside_deck_does_not_raise_block(rot):
    b, before, _ = _block(rot, {'side': 'top', 'dx': 12.0, 'dy': 1.0})
    w, h = b.effective_size()
    assert before[1] > 25 and w == before[0]
    assert h == pytest.approx(9 + 4.6, abs=0.01)             # 橋寬＋下方尺寸圖名＋上緣少許留白


@pytest.mark.parametrize('pos', ({}, {'side': 'top', 'dx': 0.0, 'dy': 5.0}))
def test_text_above_deck_is_inside_block(pos):
    b, _, text = _block(90, pos)
    top = b.y + b.effective_size()[1]
    assert text.y < top < text.y + 0.6


def test_scaled_vertical_and_saved_blocks():
    b, _, _ = _block(90, {'side': 'top', 'dx': 12.0, 'dy': 1.0}, scale_x=0.5)
    assert b.effective_size()[1] == pytest.approx(4.5 + 4.6, abs=0.01)
    assert 'flat' not in b.to_dict()
    b.rotation = 0
    assert b.effective_size()[0] == pytest.approx(b.width * 0.5, abs=0.01)
    v, before, _ = _block(0, {})
    assert v.flat is None and before[0] - 13 < v.effective_size()[0] <= before[0] and before[1] - 1 < v.effective_size()[1] <= before[1]
