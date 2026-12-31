"""v11.30：橋台、橋墩折斷，資訊列一致，歷史操作紀錄清除，封面與目錄排版預覽。"""
from __future__ import annotations

import json
import math

import ezdxf
import pytest

from bridgerepair.core import abutment, cad_export, cover_sheet as cs, folders, history, pier, workspace
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation
from bridgerepair.core.cad.primitives import _setup_doc
from bridgerepair.core.cad.view_supports import _draw_pier_elevation, _draw_pier_side
from bridgerepair.core.section import compute_section_model

from .test_v480 import sd  # noqa: F401
from .test_v730 import _rows, _texts

BRIDGE = {'spans': '3', 'length': '60', 'distribution': '3@20M', 'full_width': '9', 'width_min': '8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
          'girder_count': '4', 'girder_height': '1.2', 'girder_width': '0.4', 'cantilever_width': '0.8', 'inner_slab_width': '1.9', 'height_now': '8.5'}


def _models():
    sec = compute_section_model(BRIDGE)
    return sec, abutment.compute_abutment_model(sec, None, clearance_m=8.5), pier.compute_pier_model(sec, None, clearance_m=8.5, span_count=3)


# ------------------------------------------------------------ 折斷
def test_view_break_models():
    _sec, ab, pm = _models()
    assert abutment.abutment_view_break(ab, 0) is ab and abutment.abutment_view_break(ab, 50) is ab
    cut = abutment.abutment_view_break(ab, 2.0)
    assert cut.clearance + cut.break_h == pytest.approx(2.0) and cut.clearance == ab.clearance
    low = abutment.abutment_view_break(ab, 0.05)                                   # 至少看得到支承與橋座
    assert low.clearance + low.break_h == pytest.approx(ab.bearing_h + 0.2)
    assert pier.pier_view_break(pm, 0) is pm and pier.pier_view_break(pm, 50) is pm
    p2 = pier.pier_view_break(pm, 2.0)
    assert p2.drawn_shaft_h == 2.0 and p2.drawn_foot_h == 0 and p2.pier_height_m == pm.pier_height_m
    assert p2.cut_base_m == pytest.approx(pm.drawn_foot_h + pm.drawn_shaft_h - 2.0) and p2.mirrored().cut_base_m == p2.cut_base_m


def test_pier_shapes_keep_their_heights():
    from bridgerepair.core.component_pick import pier_shapes, pier_side_shapes
    _sec, _ab, pm = _models()
    cut = pier.pier_view_break(pm, 2.0)
    for shapes in (lambda p: pier_shapes(p, 1, af_cap_h=1.0), lambda p: pier_side_shapes(p, 1, 'left', af_cap_h=1.0)):
        a, b = ([s.bbox() for s in shapes(p)] for p in (pm, cut))
        tops = [sorted({round(y + h, 3) for _x, y, _w, h in v})[-2:] for v in (a, b)]
        assert tops[0] == tops[1] and min(y for _x, y, _w, _h in b) == pytest.approx(cut.cut_base_m)


@pytest.mark.parametrize('side', [False, True])
def test_pier_dxf_annotation_stays_on_the_cap(side):
    """折斷後標註仍在帽梁的同一位置，圖高減少。"""
    sec, _ab, pm = _models()
    z = pm.drawn_foot_h + pm.drawn_shaft_h + 0.1
    ann = DefectAnnotation(id='a', view='pier_left' if side else 'pier', span_index=1, x=0.4, y=z, width=0.4, height=0.3, target_no='No.1')
    out = []
    for p in (pm, pier.pier_view_break(pm, 2.0)):
        doc = ezdxf.new('R2010')
        _setup_doc(doc)
        msp = doc.modelspace()
        if side:
            _draw_pier_side(msp, p, sec, 0.0, 0.0, [ann], side='left', pier_no=1, scale=100, k=1.0)
        else:
            _draw_pier_elevation(msp, p, 0.0, 0.0, [ann], scale=100, k=1.0, sec=sec)
        mark = min(v[1] for e in msp.query('HATCH') for path in e.paths if hasattr(path, 'vertices') for v in path.vertices)
        top = max(q[1] for e in msp.query('LWPOLYLINE') for q in e.get_points())
        out.append((top - mark, top))
    assert out[0][0] == pytest.approx(out[1][0], abs=1e-6)
    assert out[0][1] - out[1][1] == pytest.approx(pier.pier_view_break(pm, 2.0).cut_base_m, abs=1e-6)


def _export_height(kind, **breaks):
    plan = sl.SheetLayoutPlan(**breaks)
    plan.blocks = [sl.LayoutBlock(id='b', kind=kind, label='圖', x=10, y=10, width=20, height=30, ref=1)]
    doc, _p = cad_export.build_preview_dxf_doc(None, '橋', BRIDGE, scale=100, annotations=[], layout_plan=plan)
    pts = [q for e in doc.modelspace().query('LINE[layer=="2"]') for q in (e.dxf.start, e.dxf.end)]
    pts += [q for e in doc.modelspace().query('LWPOLYLINE[layer=="2"]') for q in e.get_points()]
    ys = [q[1] for q in pts if q[0] < 30]                      # 沒插入橋墩圖塊時，右側另有舊版固定位置的橋墩圖
    return max(ys) - min(ys)


@pytest.mark.parametrize('kind,field', [(sl.BLOCK_SECTION_ABUT, 'abut_break_m'), (sl.BLOCK_PIER, 'pier_break_m'), (sl.BLOCK_PIER_LEFT, 'pier_break_m')])
def test_exported_drawing_is_cut(kind, field):
    whole, cut = _export_height(kind), _export_height(kind, **{field: 2.0})
    assert whole - cut > 5.0
    other = {'abut_break_m': 'pier_break_m', 'pier_break_m': 'abut_break_m'}[field]
    assert _export_height(kind, **{other: 2.0}) == pytest.approx(whole)


def test_break_saved_only_when_set():
    d = sl.SheetLayoutPlan().to_dict()
    assert 'abut_break_m' not in d and 'pier_break_m' not in d                    # 沒用到折斷的橋不必重新匯出
    back = sl.SheetLayoutPlan.from_dict(json.loads(json.dumps(sl.SheetLayoutPlan(abut_break_m=2.5, pier_break_m=3.0).to_dict())))
    assert (back.abut_break_m, back.pier_break_m) == (2.5, 3.0) and sl.SheetLayoutPlan.from_dict({'abut_break_m': 'x'}).abut_break_m >= 0
    new = sl.SheetLayoutPlan()
    new.copy_detail_settings(back)
    assert (new.abut_break_m, new.pier_break_m) == (2.5, 3.0)


def _load(sd):  # noqa: F811
    sec, ab, pm = _models()
    sd.set_model(sec, '測試橋')
    sd.set_abutment_model(sec, ab)
    sd.set_pier_model(sec, pm)
    return ab, pm


def test_break_controls(sd):  # noqa: F811
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.diagram_tabs import TAB_PIER, TAB_SECTION
    ab, pm = _load(sd)
    z = pm.drawn_foot_h + pm.drawn_shaft_h + 0.1
    sd.set_annotations([DefectAnnotation(id='p', view='pier', span_index=1, x=1, y=z, width=0.5, height=0.3),
                        DefectAnnotation(id='s', view='section', output_group='A1', x=1, y=-6.0, width=0.5, height=0.3)])
    got = []
    sd.layout_changed.connect(got.append)
    ctx = sd.layout_composer._place_context
    sd.show_tab(TAB_SECTION)
    sd.abut_break_spin.setValue(3.0)
    assert sd.bridge_canvas._abut.break_h == pytest.approx(3.0 - ab.clearance) and sd.side_canvas._abut.break_h == ab.break_h      # 側視圖不受影響
    assert sd.sheet_layout().abut_break_m == 3.0 and got and ctx()['clearance_m'] == pytest.approx(3.0)
    assert '1 處' in sd.abut_break_warn.text() and not sd.abut_break_warn.isHidden() and sd.pier_break_warn.isHidden()
    sd.abut_break_spin.setValue(0.0)
    assert sd.bridge_canvas._abut is ab and sd.abut_break_warn.isHidden()
    sd.show_tab(TAB_PIER)
    QApplication.processEvents()
    for face in range(sd.pier_face_box.count()):
        sd.pier_face_box.setCurrentIndex(face)
        sd.pier_break_spin.setValue(0.0)
        sd.pier_canvas.grab()
        tf = sd.pier_canvas.overlay.transform()
        shapes = {s.label if hasattr(s, 'label') else i: s.bbox() for i, s in enumerate(sd.pier_canvas.component_shapes())}
        sd.pier_break_spin.setValue(2.0)
        sd.pier_canvas.grab()
        assert sd.pier_canvas.overlay.transform().sy > tf.sy                       # 圖面放大
        after = max(b[1] + b[3] for b in (s.bbox() for s in sd.pier_canvas.component_shapes()))
        assert after == pytest.approx(max(b[1] + b[3] for b in shapes.values())) and sd.pier_break_warn.isHidden()
        xs, ys = sd._pier_snap_edges()
        assert any(math.isclose(y, z - 0.1, abs_tol=1e-6) for y in ys)            # 帽梁底仍可吸附
    assert sd.sheet_layout().pier_break_m == 2.0 and ctx()['pier_height_m'] == 2.0
    assert sd.side_canvas._pier.break_h_on == pm.break_h_on
    # 換橋：帶回各橋自己的折斷
    other = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=3)
    other.abut_break_m = 1.5
    sd.set_sheet_layout_context(bridge_name='乙橋', full_width_m=9.0, span_length_m=20.0, saved_plan=other)
    assert (sd.abut_break_spin.value(), sd.pier_break_spin.value()) == (1.5, 0.0) and sd.pier_canvas.drawn_pier().cut_base_m == 0


# ------------------------------------------------------------ 資訊列一致
def test_bars_and_controls_share_one_size(sd):  # noqa: F811
    from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QPushButton

    from bridgerepair.ui.info_bar import BAR_H, CTRL_H, InfoBar
    _load(sd)
    tops, tabs = set(), sd.diagram_tabs
    for i in range(tabs.count()):
        tabs.setCurrentIndex(i)
        QApplication.processEvents()
        bar = min((b for b in tabs.widget(i).findChildren(InfoBar) if b.isVisible()), key=lambda b: b.mapTo(sd, b.rect().topLeft()).y())
        tops.add((bar.mapTo(sd, bar.rect().topLeft()).y(), bar.height()))
        for b in tabs.widget(i).findChildren(InfoBar):
            assert b.height() == BAR_H and '#eef5ff' in b.styleSheet()
            assert not [(type(w).__name__, w.objectName(), w.height()) for kind in (QAbstractSpinBox, QComboBox, QPushButton) for w in b.findChildren(kind)
                        if w.isVisible() and w.height() != CTRL_H]
    assert len(tops) == 1                                                          # 切換分頁時位置不跳動
    for w in (sd.view_box, sd.show_abut_cb, sd.sec_abut_end_box, sd.sec_railing_chk, sd.abut_break_spin):
        assert sd.status_frame.isAncestorOf(w)
    assert not hasattr(sd, 'max_btn') and not hasattr(sd, 'detach_btn')


def test_problem_text_is_red_on_the_same_blue(sd):  # noqa: F811
    css = sd.status_frame.styleSheet()
    sd.status_frame.set_state('error')
    assert sd.status_frame.styleSheet() == css and 'bold' in sd.status_lbl.styleSheet()


def test_bar_follows_the_theme(sd):  # noqa: F811
    from PySide6.QtCore import QObject

    from bridgefill.ui import theme

    class OnlyThisWindow(QObject):
        """只對這個視窗切換主題：套到整個程式時，前面測試留下的上萬個元件都要重畫，全套測試會卡好幾分鐘。"""
        setStyle = lambda self, _s: None                                           # noqa: E731
        setPalette = lambda self, p: sd.window().setPalette(p)                     # noqa: E731
        setStyleSheet = lambda self, css: sd.window().setStyleSheet(css)           # noqa: E731

    app = OnlyThisWindow()
    try:
        theme.apply(app, 'dark')
        assert '#172c47' in sd.status_frame.styleSheet() and theme.tokens('dark')['surface'] in sd.abut_break_spin.styleSheet()
        theme.apply(app, 'light')
        assert '#eef5ff' in sd.status_frame.styleSheet() and '#ffffff' in sd.abut_break_spin.styleSheet()
    finally:
        theme.apply(app, 'light')


# ------------------------------------------------------------ 歷史操作紀錄
def test_clear_history(tmp_path, monkeypatch):
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication, QMessageBox

    from bridgerepair.ui.history_dialog import HistoryDialog
    app = QApplication.instance() or QApplication([])
    folder, other = folders.ensure(tmp_path / '01.甲橋'), folders.ensure(tmp_path / '02.乙橋')
    for f in (folder, other):
        history._sessions.clear()
        for x in (1.0, 2.0):
            workspace.save_bridge_annotations(f, [DefectAnnotation(id='a', view='plan', x=x, y=1, width=1, height=1)], diagram_state={})
    now = history.read_current(folder)
    dlg = HistoryDialog(folder, '甲橋')
    assert '歷史操作紀錄' in dlg.windowTitle() and dlg.list.count() == 1 and dlg.clear_btn.isEnabled()
    answer = [QMessageBox.StandardButton.No]
    monkeypatch.setattr(QMessageBox, 'question', staticmethod(lambda *a, **k: answer[0]))
    dlg.clear_history()
    assert len(history.versions(folder)) == 1
    answer[0] = QMessageBox.StandardButton.Yes
    dlg.clear_history()
    assert history.versions(folder) == [] and dlg.list.count() == 0 and not dlg.clear_btn.isEnabled() and not dlg.ok_btn.isEnabled()
    assert history.read_current(folder) == now and len(history.versions(other)) == 1        # 目前內容與別座橋不受影響
    dlg.deleteLater()
    app.processEvents()


# ------------------------------------------------------------ 封面與目錄
def test_cover_tweaks_move_only_that_item(tmp_path):
    rows, st = _rows(3), cs.CoverState()
    base, sheets = cs.draw_cover(rows, st)
    assert [i.key for i in sheets.items if '/' not in i.key] == ['agency', 'project', 'dispatch', 'stage', 'date', 'table', 'list_title', 'A', 'S', 'ST', 'T', 'M']
    st.set_tweak('project', 3.0, -2.0, 1.5)
    st.set_tweak('table', 0.0, 1.0)
    st.set_tweak('date', 0.0, 0.0)
    assert set(st.tweaks) == {'project', 'table'}
    doc, moved = cs.draw_cover(rows, st)
    name = st.titles['project']
    a, b = _texts(base), _texts(doc)
    assert b[name].dxf.align_point.x - a[name].dxf.align_point.x == pytest.approx(3.0) and b[name].dxf.align_point.y - a[name].dxf.align_point.y == pytest.approx(-2.0)
    assert b[name].dxf.height == pytest.approx(a[name].dxf.height * 1.5)
    assert b['橋1'].dxf.align_point.y - a['橋1'].dxf.align_point.y == pytest.approx(1.0) and b[st.titles['date']].dxf.align_point == a[st.titles['date']].dxf.align_point
    box = {i.key: i.box for i in moved.items}['table']
    lines = [q for e in doc.modelspace().query('LINE') if e.dxf.start.y > 60 for q in (e.dxf.start, e.dxf.end)]
    assert box[0] <= min(q.x for q in lines) + 1e-6 and box[3] >= max(q.y for q in lines) - 1e-6
    # 存檔、讀回與匯出一致；壞掉的內容略過
    f = cs.save_state(tmp_path, st, rows)
    assert cs.load_state(tmp_path).tweaks == st.tweaks
    out = _texts(ezdxf.readfile(cs.export_cover(rows, cs.load_state(tmp_path), tmp_path / 'out')))
    assert out[name].dxf.align_point.x == pytest.approx(b[name].dxf.align_point.x)
    raw = json.loads(f.read_text(encoding='utf-8'))
    raw['tweaks'] = {'date': {'dx': 'x'}, 'stage': 5, 'agency': {'scale': 99}}
    f.write_text(json.dumps(raw), encoding='utf-8')
    assert cs.load_state(tmp_path).tweaks == {'agency': {'scale': cs.SCALE_MAX}}


@pytest.mark.parametrize('n', (3, 40))
def test_every_entity_belongs_to_its_page(n):
    doc, sheets = cs.draw_cover(_rows(n), cs.CoverState())
    seen = [h for v in sheets.page_handles.values() for h in v]
    assert len(seen) == len(set(seen)) == len(doc.modelspace()) and set(sheets.page_handles) == set(range(len(sheets.codes)))
    for it in sheets.items:                                                        # 物件範圍落在自己的圖頁內
        x, y = sheets.model_origin_of_page(it.page)
        assert x <= it.box[0] and it.box[2] <= x + sheets.sheet_width_m and y <= it.box[1] and it.box[3] <= y + sheets.sheet_height_m, it


def test_cover_composer(tmp_path):
    pytest.importorskip('PySide6')
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui.cover_composer import CoverComposer, CoverSource
    app = QApplication.instance() or QApplication([])
    c = CoverComposer()

    def source():
        rows, st = _rows(3), cs.load_state(tmp_path)
        cs.apply_state(rows, st)
        return CoverSource(rows, st, tmp_path, tmp_path / 'out', '斗六')
    c.source = source
    c.resize(1300, 800)
    c.show()
    app.processEvents()
    cv = c.canvas
    c.grab()
    assert c.page_list.count() == 7 and cv.scene is not None and c.bridge_list.count() == 3
    item = next(i for i in cv.items() if i.key == 'stage')
    at = cv._box(item).center().toPoint()
    k = cv._sheet_rect().width() / c._sheets.sheet_width_m
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=at)
    assert cv.key == 'stage' and c.dx_spin.isEnabled() and '圖說階段' in c.status.label.text()
    QTest.mouseMove(cv, at + QPointF(30, 0).toPoint())
    QTest.mouseMove(cv, at + QPointF(50, 20).toPoint())
    c.grab()
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=at + QPointF(50, 20).toPoint())
    assert c.dx_spin.value() == pytest.approx(50 / k, abs=0.02) and c.dy_spin.value() == pytest.approx(-20 / k, abs=0.02)
    assert cs.load_state(tmp_path).tweaks['stage']['dx'] == pytest.approx(50 / k, abs=0.01)       # 立即存檔
    x = c.dx_spin.value()
    QTest.keyClick(cv, Qt.Key.Key_Right)
    QTest.keyClick(cv, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert c.dx_spin.value() == pytest.approx(x + 0.6, abs=0.02)
    c.scale_spin.setValue(1.2)
    assert c.data.state.tweak('stage')[2] == 1.2
    for _ in range(4):
        c.undo()
    assert not c.data.state.tweaks and not c.undo_btn.isEnabled()
    c.redo()
    assert 'stage' in c.data.state.tweaks and c.reset_btn.isEnabled()
    c.reset_item('stage')
    assert not c.data.state.tweaks
    for _ in range(300):                                                           # 不會移出圖框
        QTest.keyClick(cv, Qt.Key.Key_Up) if _ < 2 else cv.moved.emit('stage', *cv.clamp(cv.item(), 9.0, 9.0)) if any(cv.clamp(cv.item(), 9.0, 9.0)) else None
    y = cv.item().box[3] - c._sheets.model_origin_of_page(0)[1]
    assert y <= c._sheets.sheet_height_m - 0.8 + 1e-6
    c.bridge_list.item(2).setCheckState(Qt.CheckState.Unchecked)
    c.redraw()
    assert len(c.chosen()) == 2 and len(cs.load_state(tmp_path).checked) == 2 and '2 座' in c.bridge_head.text()
    c.page_list.setCurrentRow(1)
    assert cv.page == 1 and cv.key == '' and {i.key for i in cv.items()} >= {'A', 'S', 'ST'}
    assert c.export().is_file()
    for i in range(3):
        c.bridge_list.item(i).setCheckState(Qt.CheckState.Unchecked)
    c.redraw()
    assert not c.export_btn.isEnabled() and c.export() is None
    c.source = lambda: None
    c.reload()
    c.grab()
    assert c.page_list.count() == 0 and '沒有已建檔' in cv.message
    c.deleteLater()
    app.processEvents()


def test_notes_dialog_has_no_repair_heights(sd, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QDialog, QLabel, QSpinBox
    seen = []
    monkeypatch.setattr(QDialog, 'exec', lambda d: seen.append(([w.text() for w in d.findChildren(QLabel)], d.findChildren(QSpinBox))) or 0)
    sd.layout_composer.edit_notes()
    assert seen and not seen[0][1] and not any('修補高度' in t for t in seen[0][0])
