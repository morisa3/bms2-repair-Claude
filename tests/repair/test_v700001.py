"""v7.00.001：側視圖外框不為沒有引線說明的圖預留右側寬度；側面標籤不互相重疊；引線說明中文長行依欄寬換行。"""
from __future__ import annotations

import pytest

from .test_v480 import BRIDGE, _side

from bridgerepair.core import cad_export
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation

RAIL = DefectAnnotation(id='r', view='side_left', span_index=3, x=2.0, y=1.4, width=1.0, height=0.4, target_no='No.5', component_code='S3-L護欄',
                        method='UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b，另依現場狀況調整修補範圍')


def _draw(anns, **kw):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3, scale=100)
    b = sl.LayoutBlock(id='s', kind=sl.BLOCK_SIDE_LEFT, label='S3', x=10, y=20, width=20 + 3.4 + 13, height=9, ref=3, **kw)
    lay.blocks = [b]
    doc, _ = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=anns, layout_plan=lay)
    return b, doc.modelspace()


@pytest.mark.parametrize('cs', (1.0, 0.5))
def test_width_without_callout(cs):
    b, _ = _draw([_side()], custom_scale=cs)
    assert b.effective_size()[0] == pytest.approx(min(36.4 * cs, 20 * cs + 3.4), abs=0.02)
    assert 'fit' not in b.to_dict()


def test_width_with_callout_covers_wrapped_text():
    b, msp = _draw([RAIL])
    mt = next(e for e in msp.query('MTEXT') if 'No.5' in e.plain_text())
    lines = mt.plain_text().split('\n')
    widest = max(sum(1.0 if ord(c) > 0x2E7F else 0.55 for c in ln) for ln in lines) * mt.dxf.char_height
    assert widest <= mt.dxf.width and '另依現場' in ''.join(lines)
    assert 24 < b.effective_size()[0] <= 36.4 and mt.dxf.insert.x + widest <= b.x + b.effective_size()[0]


def test_reserve_only_for_views_with_own_callouts():
    assert sl.callout_block_kinds([_side()]) == () and sl.callout_block_kinds([RAIL]) == (sl.BLOCK_SIDE_LEFT,)


def test_tags_do_not_overlap_each_other_or_other_defects():
    anns = [_side('a', x=18.7, width=1.3, y=0.4, height=0.5), _side('b', x=18.0, width=2.0, y=0.0, height=0.2),
            _side('c', x=15.0, width=1.0, y=0.0, height=0.6), _side('d', x=16.5, width=1.0, y=0.1, height=0.5)]
    _b, msp = _draw(anns)
    tags = [e for e in msp.query('TEXT') if e.dxf.text.startswith('No.2 3G1')]
    boxes = []
    for e in tags:
        p, half = e.dxf.align_point, 0.5 * 0.4 * 0.7 * len(e.dxf.text)
        boxes.append((p.x - half, p.y, p.x + half, p.y + 0.4))
    assert len(boxes) == 4 and min(t[0] for t in boxes) >= 12.4                 # 不超出跨長左緣，避開左側尺寸
    for i, a in enumerate(boxes):
        for c in boxes[i + 1:]:
            assert a[2] <= c[0] or c[2] <= a[0] or a[3] <= c[1] or c[3] <= a[1]
    # 標籤不壓在其他缺失範圍上（剖面線外框）
    hatches = [[v for path in h.paths for v in getattr(path, 'vertices', [])] for h in msp.query('HATCH')]
    for vs in (v for v in hatches if v):
        hx0, hx1, hy0, hy1 = min(v[0] for v in vs), max(v[0] for v in vs), min(v[1] for v in vs), max(v[1] for v in vs)
        for t in boxes:
            assert t[2] <= hx0 or t[0] >= hx1 or t[1] >= hy1 - 1e-6 or t[3] <= hy0 + 1e-6
