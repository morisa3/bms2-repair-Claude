"""v6.90.002：橫式平面圖手動擺放的引線文字可放到圖塊外側，DXF 與製圖區位置一致，只受圖框限制。"""
from __future__ import annotations

import pytest

from .test_v630001 import _dxf, _edges, _touches_title


@pytest.mark.parametrize('rot', (90, 270))
def test_text_dragged_beside_deck_stays_there(rot):
    # 缺失中心在跨中（20m 跨長），文字拖到橋端外側 2m、文字框低於橋面上緣；引線垂直線拖進橋面內
    anns = _edges({'side': 'top', 'dx': 12.0, 'dy': -2.0})
    for a in anns:
        a.leader_line = {'h_trunk': -7.0}
    body, text, lines = _dxf(anns, rot)
    x = text.dxf.insert.x
    assert x == pytest.approx(body.x + 12.0, abs=0.01) and x > body.x + 10.0          # 不壓到橋面
    title_y = text.dxf.insert.y - text.dxf.char_height / 2.0
    trunk = body.x + 10.0 - 7.0
    assert _touches_title(text, lines)
    assert any(abs(y1 - title_y) < 0.01 and abs(y2 - title_y) < 0.01 and abs(min(x1, x2) - trunk) < 0.01 for x1, y1, x2, y2 in lines)


def test_text_is_still_kept_inside_page_frame():
    body, near, _ = _dxf(_edges({'side': 'top', 'dx': 12.0, 'dy': 3.0}), 90)
    _b, far, _ = _dxf(_edges({'side': 'top', 'dx': 60.0, 'dy': 3.0}), 90)
    assert near.dxf.insert.x < far.dxf.insert.x < body.x + 60.0
