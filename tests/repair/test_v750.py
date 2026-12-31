"""v7.50：對齊輔助線、清晰預覽、圖面清單收合、說明空白依實際計算、橋墩主梁編號、畫法更新提醒。"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from .test_v480 import BRIDGE
from .test_v720 import ANNS, _build, diagram  # noqa: F401
from .test_v740 import CTX, PIER, UP, _plan

from bridgerepair.core import cad_export, dxf_status, folders
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core.snap_guides import snap


def test_snap_edges_center_and_text():
    other = (10.0, 10.0, 20.0, 30.0)
    dx, dy, g = snap((10.3, 40.0, 17.3, 45.0), [other], 0.5)
    assert dx == pytest.approx(-0.3) and dy is None and g == [(10.0, 10.0, 10.0, 45.0)]
    dx, dy, _g = snap((12.2, 29.8, 18.2, 35.0), [other], 0.5)
    assert dx == pytest.approx(-0.2) and dy == pytest.approx(0.2)                     # 中心對中心、底對頂
    assert snap((1.0, 1.0, 2.0, 2.0), [other], 0.5) == (None, None, [])
    dx, _dy, g = snap((48.8, 1, 50.8, 2), [], 0.5, frame=(0, 0, 100, 50))
    assert dx == pytest.approx(0.2) and g[0][0] == 50
    dx, dy, _g = snap((10.2, 50, 13, 52), [other], 0.5, text=True)
    assert (dx, dy) == (pytest.approx(-0.2), None)
    assert snap((13.0, 28.1, 19.8, 30.2), [other], 0.5, text=True)[:2] == (None, pytest.approx(-0.2))    # 右緣不吸附，頂緣對齊


@pytest.mark.parametrize('kind', (sl.BLOCK_PLAN_LOWER, sl.BLOCK_SECTION, sl.BLOCK_PIER))
def test_note_space_only_when_there_are_notes(kind):
    for anns, wide in (([], False), ([replace(a) for a in ANNS[kind]], True)):
        plan = _plan([(kind, 0 if kind == sl.BLOCK_SECTION else 1, 3, 20)])
        b = plan.blocks_on_page(0)[0]
        b.width = 9 + 3.4 + sl.CALLOUT_RESERVE_W_M
        cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=anns, layout_plan=plan)
        assert (b.effective_size()[0] > 18) is wide
        assert 'fit' not in b.to_dict() and b.width > 20


def test_pier_girder_numbers_front_and_back():
    def tags(kind):
        plan = _plan([(kind, 2, 3, 20)])
        doc, _ = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=[], layout_plan=plan)
        return sorted((e.dxf.align_point.x, e.dxf.text) for e in doc.modelspace().query('TEXT') if 'G' in e.dxf.text)
    front, back = tags(sl.BLOCK_PIER), tags(sl.BLOCK_PIER_BACK)
    assert front and [t for _x, t in front] == [f'2G{i}' for i in range(1, len(front) + 1)]
    assert [t for _x, t in back] == [f'3G{i}' for i in range(len(front), 0, -1)]


def test_stale_when_drawing_method_changed(tmp_path):
    f = folders.ensure(tmp_path / '01.甲')
    for blocks, stale in (([(PIER, 1, 3, 20)], True), ([(sl.BLOCK_LOCATION, 0, 3, 20)], False)):
        sl.save_sheet_layout(f, _plan(blocks))
        dxf_status.record_export(f, tmp_path / 'a.dxf', [])
        assert dxf_status.check(f) is None
        p = f / folders.BASIC / dxf_status.STATE_FILE
        raw = json.loads(p.read_text(encoding='utf-8'))
        raw.pop('draw_revisions')                                                   # 7.40 以前匯出
        p.write_text(json.dumps(raw), encoding='utf-8')
        st = dxf_status.check(f)
        assert (st is not None and '畫法' in st.reason) is stale


def test_settings_saved_atomically(tmp_path):
    from bridgerepair.ui.settings import Settings
    Settings(list_path='甲').save(tmp_path / 'a' / 's.json')
    assert json.loads((tmp_path / 'a' / 's.json').read_text(encoding='utf-8'))['list_path'] == '甲' and not list(tmp_path.rglob('*.tmp'))


# ------------------------------------------------------------ 畫面
def test_drag_block_snaps_and_alt_does_not(diagram):  # noqa: F811
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    c = diagram.layout_composer
    cv, plan = c.canvas, c.plan()
    lower = next(b for b in plan.blocks if b.visible)
    up = next(b for b in plan.blocks if b.kind == UP)
    up.visible, up.page, up.x, up.y = True, 0, 50.0, 12.0
    cv.set_callouts(None)

    def drag(to_x, mods):
        up.x = 50.0
        p0 = cv._model_to_screen(up.x + 1, up.y + 1, cv._sheet_rect, cv._px_per_m)
        p1 = cv._model_to_screen(to_x + 1, up.y + 1, cv._sheet_rect, cv._px_per_m)
        ev = lambda t, p, b: QMouseEvent(t, QPointF(p), QPointF(p), Qt.MouseButton.LeftButton, b, mods)  # noqa: E731
        cv.mousePressEvent(ev(QEvent.Type.MouseButtonPress, p0, Qt.MouseButton.LeftButton))
        cv.mouseMoveEvent(ev(QEvent.Type.MouseMove, p1, Qt.MouseButton.LeftButton))
        guides = list(cv._guides)
        cv.grab()
        cv.mouseReleaseEvent(ev(QEvent.Type.MouseButtonRelease, p1, Qt.MouseButton.NoButton))
        return guides
    edge = lower.x + lower.effective_size()[0]
    assert drag(edge + 0.23, Qt.KeyboardModifier.NoModifier) and up.x == pytest.approx(edge, abs=0.011)
    assert not cv._guides
    assert not drag(edge + 0.23, Qt.KeyboardModifier.AltModifier) and up.x != pytest.approx(edge, abs=0.05)


def test_preview_redrawn_at_screen_resolution(diagram):  # noqa: F811
    from PySide6.QtWidgets import QApplication
    from bridgerepair.ui.diagram_tabs import TAB_LAYOUT
    c = diagram.layout_composer
    diagram.diagram_tabs.setCurrentIndex(TAB_LAYOUT)
    diagram.show()
    c._cad_timer.stop()
    c.refresh_cad_preview()
    QApplication.processEvents()
    c.canvas.repaint()
    assert c.canvas._tile is not None
    for z in (1.0, 4.0):
        c.canvas_zoom.set_zoom(z)
        QApplication.processEvents()
        c.canvas._tile_cost = 0.0
        c.canvas.repaint()
        (ratio, sheet, area), img = c.canvas._tile
        assert sheet == c.canvas._sheet_rect and (img.width(), img.height()) == (round(area.width() * ratio), round(area.height() * ratio))
        view = c.canvas_zoom.viewport()
        assert img.width() <= (view.width() + 330) * ratio and img.height() <= (view.height() + 250) * ratio      # 只畫看得到的範圍
    diagram.hide()


def test_page_filter_draws_same_page():
    from bridgerepair.ui.cad_preview_render import build_page_scene
    plan = _plan([(UP, 1, 3, 20)], [(PIER, 1, 3, 20)])
    doc, active = cad_export.build_preview_dxf_doc(None, '橋', {**BRIDGE, 'spans': '3'}, annotations=[], layout_plan=plan)
    for p in (0, 1):
        full = build_page_scene(doc, active, p).render(800, 558)
        assert build_page_scene(doc, active, p, only=cad_export.page_filter(doc, p)).render(800, 558) == full


def test_drawing_list_folds_other_spans():
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui.layout_drawings import _GROUP_ROLE
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer
    c = SheetLayoutComposer()
    c.set_bridge_context(bridge_name='甲', **CTX, saved_plan=_plan([(UP, 2, 3, 20)], []))
    lst = c.drawing_list

    def shown(span):
        rows = [lst.item(i) for i in range(lst.count()) if str(lst.item(i).data(_GROUP_ROLE)).startswith(span)]
        return not rows[1].isHidden(), rows[0]
    assert [shown(s)[0] for s in ('S1', 'S2', 'S3')] == [False, True, False]             # 只展開目前圖頁用到的橋跨
    assert '已插入 1' in shown('S2')[1].text()
    c._on_drawing_item_clicked(shown('S3')[1])
    assert shown('S3')[0] and shown('S3')[1].text().startswith('▾')
    row = next(lst.item(i) for i in range(lst.count()) if lst.item(i).text().strip() == 'S2上構平面')
    c._on_drawing_item_clicked(row)
    assert not c.plan().blocks_on_page(0) and shown('S2')[0]                              # 取消勾選後不會突然收起
    c._toggle_all_groups()
    assert c.fold_btn.text() == '全部展開' and not any(shown(s)[0] for s in ('S1', 'S2', 'S3'))
    c._toggle_all_groups()
    assert c.fold_btn.text() == '全部收合' and all(shown(s)[0] for s in ('S1', 'S2', 'S3'))
    c.set_bridge_context(bridge_name='乙', **{**CTX, 'span_count': 2})
    assert shown('S1')[0] and shown('S2')[0]                                              # 換橋後重新決定；兩跨以下不收合
    c.deleteLater()
