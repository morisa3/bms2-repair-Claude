"""v8.80：水流方向各圖面一致；橋墩立面圖兩側尺寸齊平。"""
from __future__ import annotations

import pytest

pytest.importorskip('PySide6.QtWidgets')

from bridgerepair.core import annotations as an, cad_export, sheet_layout as sl
from bridgerepair.core import flow
from bridgerepair.core import layout_catalog
from bridgerepair.core.cad import _state
from bridgerepair.ui.diagram_tabs import TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

from .test_v510 import BRIDGE, _pick, _show, _shown, sd  # noqa: F401

DIRS = [d for d, _t in flow.FLOW_CHOICES if d]


def _dirs(w):
    return [w.flow_dir_box.itemData(i) for i in range(w.flow_dir_box.count()) if w.flow_dir_box.itemData(i) in DIRS]


def test_rotation():
    rot = flow.rotate_flow_direction
    assert [rot(d, 90) for d in ('L2R', 'R2L', 'T2B', 'B2T', '')] == ['B2T', 'T2B', 'L2R', 'R2L', '']
    assert [rot(d, 270) for d in ('L2R', 'R2L', 'T2B', 'B2T')] == ['T2B', 'B2T', 'R2L', 'L2R']
    assert all(rot(rot(d, 90), 270) == d == rot(d, 0) for d in DIRS)


def test_other_views_locked_to_the_same_direction(sd):  # noqa: F811
    _show(sd, 1, 'upper')
    assert sorted(_dirs(sd)) == sorted(DIRS)
    _pick(sd, 'L2R')
    assert sorted(_dirs(sd)) == sorted(DIRS)                # 只有這張標示，仍可改方向
    _show(sd, 2, 'lower')
    assert _dirs(sd) == ['L2R'] and sd.flow_dir_box.currentData() == ''
    for tab in (TAB_SECTION, TAB_PIER, TAB_SIDE):
        sd.show_tab(tab)
        assert _dirs(sd) == ['L2R'] and sd.flow_dir_box.currentData() == ''
    _pick(sd, 'L2R')
    assert '左側視圖上游側／右側視圖下游側' in sd.flow_dir_box.currentText()
    assert sd.side_canvas._flow_dir == sd.pier_canvas._flow_dir == 'L2R'


def test_text_follows_what_is_seen(sd):  # noqa: F811
    _show(sd, 1, 'upper')
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(90))
    i = next(i for i in range(sd.flow_dir_box.count()) if '左 → 右' in sd.flow_dir_box.itemText(i))
    sd.flow_dir_box.setCurrentIndex(i)                      # 橫式選「左 → 右」，畫出來就是左 → 右
    assert sd.plan_canvas._flow_dir == 'T2B' and '左 → 右' in sd.flow_dir_box.currentText()
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(0))
    assert '上 → 下' in sd.flow_dir_box.currentText()
    sd.show_tab(TAB_SIDE)
    assert '沿橋軸方向' in sd.flow_dir_box.itemText(1)
    sd.set_all_flows('L2R')
    sd.show_tab(TAB_PIER)
    assert '左 → 右' in sd.flow_dir_box.currentText()
    sd.show_pier_page(1, True) if hasattr(sd, 'show_pier_page') else sd.pier_face_box.setCurrentIndex(1)
    assert sd.pier_is_back() and '右 → 左' in sd.flow_dir_box.currentText() and sd.flow_direction() == 'L2R'


def test_all_and_clear_keep_dragged_positions(sd):  # noqa: F811
    _show(sd, 1, 'upper')
    _pick(sd, 'R2L')
    sd._on_plan_flow_dragged(0.1, 0.2)
    _pick(sd, '#all')
    assert set(_shown(sd).values()) == {'R2L'} and len(_shown(sd)) == 20 and sd.flow_direction() == 'R2L'
    _show(sd, 3, 'lower')
    _pick(sd, '')
    assert len(_shown(sd)) == 19                            # 個別圖面仍可取消
    _show(sd, 1, 'upper')
    assert sd.plan_canvas.flow_offset_rel() == (0.1, 0.2)
    _pick(sd, '#none')
    assert not _shown(sd) and sd.flow_direction() == ''
    assert sorted(_dirs(sd)) == sorted(DIRS) and sd.flow_dir_box.findData('#none') < 0


def test_old_file_with_mixed_directions_can_be_unified(sd):  # noqa: F811
    sd.set_annotations([], flow_direction='R2L', flow_direction_upper='', flow_direction_lower='',
                       diagram_state={'flow_plans': {'upper@1': {'dir': 'L2R'}, 'upper@9': {'dir': 'T2B'}}})
    sd.show_tab(TAB_PLAN)
    _show(sd, 1, 'upper')
    assert set(_dirs(sd)) == {'L2R', 'R2L'} and '不一致' in sd.flow_dir_box.toolTip()      # 不存在的跨不計
    _pick(sd, '#all')
    assert sd.flow_direction() == 'L2R' and '不一致' not in sd.flow_dir_box.toolTip()


def test_pier_side_dims_aligned():
    def lines(*anns, spec=None):
        lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
        lay.blocks = [sl.LayoutBlock(id='s', kind=sl.BLOCK_PIER, label='圖', x=6, y=10, width=24, height=14, ref=1)]
        cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=list(anns), layout_plan=lay)
        return {d.owner or d.label: d for d in _state.DIMS if d.block == 's' and not d.horiz}

    def ann(i, x, y):
        return an.DefectAnnotation(id=i, view='pier', span_index=1, x=x, y=y, width=0.4, height=0.45, target_no='No.1', dim_v_pos='right')
    base = lines()['300'].v
    got = lines(ann('d', 8.6, 3.6), ann('e', 8.6, 1.0))
    assert got['300'].v == pytest.approx(base) == pytest.approx(got['d'].v)       # 帽梁缺失與墩高同一條線
    assert got['e'].v == pytest.approx(base + 0.55)                              # 與墩高範圍重疊者往外


@pytest.mark.parametrize('back', [False, True])
def test_pier_shows_diaphragm_codes(sd, back):  # noqa: F811
    from bridgerepair.core.cad.page_check import collect_pages, owner_at
    kind = sl.BLOCK_PIER_BACK if back else sl.BLOCK_PIER
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
    lay.blocks = [sl.LayoutBlock(id='s', kind=kind, label='圖', x=6, y=10, width=24, height=14, ref=1)]
    doc, act = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[], layout_plan=lay)
    rows = [(e.get_placement()[1].x, e.dxf.text) for i, e in enumerate(doc.modelspace())
            if owner_at(i)[0] == 's' and e.dxftype() == 'TEXT' and e.dxf.text[1:2] in ('D', 'G')]
    tags = [t for _x, t in sorted(rows) if t[1] == 'D']
    assert len(tags) >= 3 and {t[0] for t in tags} == {'2' if back else '1'}                 # 正面＝前一跨、背面＝後一跨
    order = [t for t in tags if '-S' not in t]
    assert order == sorted(order, reverse=back)                                             # 背面左右對調
    assert collect_pages(doc, act)


def test_pier_canvas_draws_codes(sd, monkeypatch):  # noqa: F811
    from PySide6.QtGui import QImage, QPainter

    from bridgerepair.core.section import compute_section_model
    from bridgerepair.core.pier import compute_pier_model
    sec = compute_section_model(BRIDGE)
    sd.set_pier_model(sec, compute_pier_model(sec, None, span_count=3))
    c = sd.pier_canvas
    seen = []

    class P(QPainter):
        def drawText(self, *a):
            seen.append(str(a[-1]))
            super().drawText(*a)
    im = QImage(1000, 640, QImage.Format.Format_ARGB32)
    qp = P(im)
    c.render_to(qp, im.rect())
    qp.end()
    codes = [code for _a, _b, code in c._diaph_tags]
    assert codes and set(codes) <= set(seen)
