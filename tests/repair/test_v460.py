"""v4.60：局部斷面圖重做、平面圖依構件分張、出圖清單依橋跨、預力 I 梁端部斷面與橫隔梁正／背面彎折。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bridgerepair.core import local_detail as ld
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, plan_part_of, plan_parts_for
from bridgerepair.core.annotation_wraps import end_diaphragm_wrap_shapes, wrap_side_labels
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model, RAILING_NJ_B
from bridgerepair.core.section_outline import pci_end_outline_points, pci_face_width_m

T_BRIDGE = {'spans': '1', 'length': '20', 'full_width': '8.5', 'width_min': '7.7', 'girder_type': 'T型梁', 'girder_count': '3',
            'girder_height': '1.2', 'girder_width': '0.4', 'cantilever_width': '0.9', 'inner_slab_width': '2.75', 'deck': '0.22',
            'railing': '0.85', 'railing_type': RAILING_NJ_B}
PCI_BRIDGE = {**T_BRIDGE, 'girder_type': '預力I型梁', 'girder_height': '1.4'}


def _ann(i, code, **kw):
    kw = {'view': 'plan', 'x': 1.0, 'y': 1.0, 'width': 1.0, 'height': 0.5, **kw}
    return DefectAnnotation(id=str(i), target_no=f'No.{i}', component_code=code, **kw)


@pytest.fixture
def widget():
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    QApplication.instance() or QApplication([])
    sd = SectionDiagramWidget()
    sec = compute_section_model(T_BRIDGE)
    sd.set_model(sec)
    sd.set_plan_model(compute_deck_plan_model(sec, None, span_lengths=[20.0]))
    sd.set_sheet_layout_context(bridge_name='測試橋', full_width_m=8.5, span_length_m=20.0)
    yield sd
    sd.deleteLater()


def test_local_detail_positions_dims_and_annotation_bends():
    sec = compute_section_model(T_BRIDGE)
    plan = compute_deck_plan_model(sec, None, span_lengths=[20.0])
    end, mid = [next(d for d in plan.diaphragms if d.is_end is e) for e in (True, False)]
    assert ld.POSITIONS[ld.KEY_DIA_END][0][0] == 'bottom' and ld.POSITIONS[ld.KEY_DIA_MID][0][0] == 'both'
    # 尺寸取自基本資料；標註的彎折長度優先於自訂值，端／中隔梁分開，主梁不受橫隔梁影響
    bends = ld.annotation_bends([_ann(1, end.code, wrap_right_m=0.5), _ann(2, mid.code, wrap_left_m=0.3, wrap_right_m=0.2)], plan)
    assert bends == {ld.KEY_DIA_END: (0.0, 0.5), ld.KEY_DIA_MID: (0.3, 0.2)}
    d = ld.build_local_detail(ld.KEY_DIA_END, sec, plan, bend_cm=25, ann_bend=bends[ld.KEY_DIA_END])
    assert max(y for _x, y in d.hatches[0]) == pytest.approx(0.5)
    assert [t for *_a, t in d.vdims] == ['背面H=50', ld.cm_text(plan.height_m or 1.2)]
    assert [t for *_a, t in d.hdims] == [ld.cm_text(plan.end_width_m)]
    # 橋面板懸臂端：未合併尺寸在下方、合併後在上方，合併圖才可點護欄線段
    s1 = ld.build_local_detail(ld.KEY_SLAB, sec, plan)
    s2 = ld.build_local_detail(ld.KEY_SLAB, sec, plan, merge_railing=True)
    assert s1.title == '橋面板懸臂端橫斷面修補示意圖' and not s1.segments and s2.segments
    assert not any(h[4] for h in s1.hdims) and all(h[4] for h in s2.hdims)
    assert '90' in [h[5] for h in s1.hdims] and '90' in [h[5] for h in s2.hdims]
    # 護欄：只有點選的線段有剖面線
    segs = ld.rail_segments(sec)
    assert not ld.build_local_detail(ld.KEY_RAIL, sec).hatches
    assert len(ld.build_local_detail(ld.KEY_RAIL, sec, rail_selected=[segs[0].id, segs[2].id]).hatches) == 2


def test_local_detail_options_follow_basic_data():
    sec = compute_section_model(T_BRIDGE)
    plan = compute_deck_plan_model(sec, None, span_lengths=[20.0])
    assert {ld.KEY_DIA_END, ld.KEY_DIA_MID} <= set(ld.available_details(sec, plan))
    plan.diaphragms = [d for d in plan.diaphragms if d.is_end]
    assert ld.KEY_DIA_MID not in ld.available_details(sec, plan)
    slab = compute_section_model({**T_BRIDGE, 'girder_type': '實心板梁', 'girder_count': ''})
    assert ld.available_details(slab, None) == [ld.KEY_SLAB, ld.KEY_RAIL]


def test_local_detail_ui_click_merge_and_roundtrip(widget):
    sd = widget
    for c in sd._local_detail_chks.values():
        c.setChecked(True)
    cv = sd.local_detail_canvas
    cv.setParent(None)
    cv.resize(1200, 800)
    cv.show()
    cv.grab()
    sid, a, b = next(h for h in cv._hits)
    mid = QPoint(round((a.x() + b.x()) / 2), round((a.y() + b.y()) / 2))
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=mid)
    # 點選只是標示，按「確認範圍」才畫剖面線
    assert sd._local_rail_segments == [] and cv._pending == {sid} and sd.local_rail_ok_btn.isEnabled()
    rail = lambda: next(d for d in cv.drawings() if d.key == ld.KEY_RAIL)          # noqa: E731
    assert not rail().hatches
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=mid)
    assert cv._pending == set() and not sd.local_rail_ok_btn.isEnabled()
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=mid)
    sd.local_rail_ok_btn.click()
    assert sd._local_rail_segments == [sid] and rail().hatches and not sd.local_rail_ok_btn.isEnabled()
    sd.local_merge_chk.setChecked(True)
    assert ld.KEY_RAIL not in [d.key for d in cv.drawings()]          # 併入橋面板圖，不另出一張
    # 標註彎折即時反映：欄位顯示標註長度並鎖住
    code = next(d.code for d in sd._plan_model.diaphragms if d.is_end)
    sd.set_annotations([_ann(1, code, wrap_left_m=0.35)])
    sd._sync_overlays()
    sd._refresh_wrap_strips()
    assert sd._local_bend_spins[ld.KEY_DIA_END].value() == 35 and not sd._local_bend_spins[ld.KEY_DIA_END].isEnabled()
    assert sd._local_pos_boxes[ld.KEY_DIA_END].currentData() == 'front'
    plan = sl.SheetLayoutPlan.from_dict(sd.layout_composer.plan().to_dict())
    assert plan.detail_merge_railing and plan.detail_rail_segments == [sid]


def test_plan_parts_by_bridge_type_and_legacy_pages():
    sec = compute_section_model(T_BRIDGE)
    parts = plan_parts_for(sec)
    assert parts == ['主梁', '橫隔梁', '橋面板']
    assert [plan_part_of(_ann(1, c), parts) for c in ('1G2', '1D1-1', '1S2-1', 'S1-L', '')] == ['主梁', '橫隔梁', '橋面板', '橋面板', '橋面板']
    culvert = compute_section_model({**T_BRIDGE, 'girder_type': '箱涵', 'girder_count': ''})
    assert culvert.is_culvert and plan_parts_for(culvert) == ['頂板', '底板']
    assert plan_part_of(_ann(1, '1S1'), ['頂板', '底板']) == '頂板'
    assert plan_part_of(_ann(1, '1S1', output_group='底板'), ['頂板', '底板']) == '底板'
    assert plan_parts_for(compute_section_model({**T_BRIDGE, 'girder_type': '實心板梁', 'girder_count': ''})) == []
    # 舊「圖面2」：標註併回、排版區塊保留位置
    raw = {'id': '1', 'view': 'plan', 'component_code': '1G1', 'output_group': '圖面2'}
    assert DefectAnnotation.from_dict(raw).output_group == ''
    blk = {'id': 'plan_lower_s2__圖面2', 'kind': 'plan_lower', 'ref': 2, 'group': '圖面2', 'x': 7.0, 'y': 8.0, 'width': 9, 'height': 9}
    plan = sl.SheetLayoutPlan.from_dict({'blocks': [blk]})
    assert [(b.id, b.group, b.x) for b in plan.blocks] == [('plan_lower_s2', '', 7.0)]


def test_part_drawings_in_dxf_keep_other_spans(tmp_path):
    """S1 插入「主梁」構件圖後，S1 總圖不再重複主梁缺失；S2 總圖的主梁缺失不受影響。"""
    from bridgerepair.core import cad_export
    vals = {**T_BRIDGE, 'spans': '2', 'length': '40', 'distribution': '2@20'}
    anns = [_ann(1, '1G1'), _ann(2, '1S1-1'), _ann(3, '2G1', span_index=2)]
    plan = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=20.0, span_count=2)
    for b in plan.blocks:
        b.visible = False
    cat = {i.key: i for i in layout_catalog.drawing_catalog(2)}
    for key in ('plan_lower', 'plan_lower__主梁', 'plan_lower_s2'):
        layout_catalog.place_drawing(plan, cat[key], 0, context={'full_width_m': 8.5, 'span_length_m': 20.0})
    doc, _ = cad_export.build_preview_dxf_doc(None, '測試橋', vals, scale=100, annotations=anns, layout_plan=plan)
    assert not doc.audit().errors
    txt = [e.plain_text() if e.dxftype() == 'MTEXT' else e.dxf.text for e in doc.modelspace() if e.dxftype() in ('MTEXT', 'TEXT')]
    for n in (1, 2, 3):
        assert sum(1 for t in txt if t.startswith(f'No.{n}')) == 1


def test_catalog_grouped_by_span():
    groups = [('plan_upper', 1, '護欄'), ('pier', 1, '橋墩'), ('plan_lower', 2, '橋面板')]
    items = layout_catalog.drawing_catalog(4, [], groups=groups, local_details={ld.KEY_GIRDER: ''})
    order = list(dict.fromkeys(i.group for i in items))
    assert order == ['位置圖與照片', '全橋平面', 'S1（A1、S1、P1）', 'S2（S2、P2）', 'S3（S3、P3）', 'S4（S4、A2）', '橫斷面', '局部斷面圖', '說明與統計']
    s1 = [i.key for i in items if i.group == order[2]]
    assert s1 == ['section_abut_a1', 'plan_upper', 'plan_upper__護欄', 'plan_lower', 'plan_lower__主梁', 'plan_lower__橫隔梁',
                  'plan_lower__橋面板', 'plan_lower__主梁＋橫隔梁', 'plan_lower__主梁＋橋面板', 'plan_lower__橫隔梁＋橋面板',
                  'pier', 'pier__橋墩', 'pier_back', 'pier_left', 'pier_right', 'abut_elev_a1', 'side_left', 'side_right',
                  'side_right__護欄內側', 'side_left__護欄內側']
    assert len({i.key for i in items}) == len(items)
    assert layout_catalog.drawing_catalog(1)[1].group == 'S1（A1、S1、A2）'


def test_pci_end_section_and_diaphragm_bend_on_abutment():
    sec = compute_section_model(PCI_BRIDGE)
    spec, h = sec.pci_spec, sec.girder_height
    face = pci_face_width_m(spec)
    gtf, gbf = float(spec['GTF']), float(spec['GBF'])
    assert face == pytest.approx(min(gtf, gbf) / (1000.0 if gtf > 100 else 100.0), abs=0.02)
    pts = pci_end_outline_points(0.0, 0.0, spec, h)
    assert max(y for _x, y in pts) - min(y for _x, y in pts) == pytest.approx(h)
    plan = compute_deck_plan_model(sec, None, span_lengths=[20.0])
    d, g1, g2 = plan.diaphragms[0], plan.girders[0], plan.girders[1]
    assert d.x0 == pytest.approx(g1.center_x + face / 2, abs=2e-3) and d.x1 == pytest.approx(g2.center_x - face / 2, abs=2e-3)
    assert wrap_side_labels(True) == ('正面', '背面') and wrap_side_labels(False) == ('左側面', '右側面')
    a = _ann(1, d.code, x=d.x0, y=0.0, width=round(d.x1 - d.x0, 2), height=0.25, wrap_left_m=0.3, wrap_right_m=0.4)
    faces = end_diaphragm_wrap_shapes([a], plan, at_start=True, girder_h_m=h, diaphragm_h_m=d.height_m)
    assert [(f, z) for _a, f, z, _p in faces] == [('背面', 0.4)]        # A1 立面由 A2 往 A1 看，看到背面
    assert a.area_m2 == pytest.approx(a.width * (0.25 + 0.7), abs=0.01)


def test_photo_popup_reopens_at_previous_size():
    """v4.70.001：照片視窗關閉再開維持原大小；並排加寬、切回單期縮回；最小化關閉後不停留在最小化。"""
    from bridgerepair.core.compare import CompareRow
    from bridgerepair.ui.offline_photo_popup import OfflinePhotoPopupDialog
    QApplication.instance() or QApplication([])
    d = OfflinePhotoPopupDialog()
    row = CompareRow('S1G1')
    screen_w = d.screen().availableGeometry().width()

    def show():
        d.show_item('current', section_name='主梁', prior_row=row, current_row=row)
        QTest.qWait(40)
    show()
    d.setGeometry(20, 30, d.minimumSizeHint().width() + 20, 560)
    single = d.geometry().getRect()
    for state in ('normal', 'max', 'max', 'min', 'esc'):
        if state == 'max':
            d.showMaximized()
        elif state == 'min':
            d.showNormal()                                        # 由最大化還原：回到原本大小
            QTest.qWait(40)
            assert d.geometry().getRect() == single
            d.showMinimized()
        QTest.qWait(40)
        d.reject() if state == 'esc' else d.close()
        assert not d.isVisible() and d._saved_geom.getRect() == single, state
        show()
        assert d.isVisible() and not d.isMinimized() and d.isMaximized() == (state == 'max')
        assert d.width() >= screen_w - 10 if state == 'max' else d.geometry().getRect() == single, state
    # 並排加寬；切回前期／本期、或並排時關閉後再開，都回到單期寬度
    for back in ('btn_prior', 'btn_current', None):
        d.btn_both.click()
        assert d.width() > single[2]
        getattr(d, back).click() if back else (d.close(), show())
        assert d.width() == single[2] and d.height() == single[3]
    # 最大化中切換不影響視窗，還原後才是單期寬度
    d.btn_both.click()
    d.showMaximized()
    QTest.qWait(40)
    d.btn_current.click()
    assert d.isMaximized()
    d.showNormal()
    QTest.qWait(40)
    assert d.width() == single[2]
    d.resize(single[2] + 60, single[3])                           # 手動調寬後最小化再還原：保留調整後的寬度
    d.showMinimized()
    QTest.qWait(40)
    d.showNormal()
    QTest.qWait(40)
    assert d.width() == single[2] + 60
    d.resize(single[2], single[3])
    d.showMinimized()
    show()                                                        # 最小化時點另一列 [照片]
    assert not d.isMinimized() and d.width() == single[2]
    d.close()
    d._saved_geom.setSize(d._saved_geom.size() / 10)              # 系統回報異常小尺寸：改用預設高度
    show()
    assert d.width() == single[2] and d.height() >= 480
    d.close()
    d.deleteLater()


def test_rail_bands_are_square_and_joined():
    """單一線段的修補帶為等厚矩形；相鄰線段連成一條。"""
    sec = compute_section_model(T_BRIDGE)
    segs = ld.rail_segments(sec)
    under = next(s for s in segs if s.p0[1] == s.p1[1] and s.p1[0] < s.p0[0])          # 外凸段底面
    (band,) = ld.rail_repair_bands(sec, [under.id])
    xs, ys = sorted({round(x, 4) for x, _y in band}), sorted({round(y, 4) for _x, y in band})
    assert xs == sorted({under.p0[0], under.p1[0]}) and ys == pytest.approx([under.p0[1], under.p0[1] + ld.STRIP_M])
    i = segs.index(under)
    assert len(ld.rail_repair_bands(sec, [s.id for s in segs[i - 1:i + 2]])) == 1
    assert len(ld.rail_repair_bands(sec, [segs[0].id, segs[2].id])) == 2
    assert min(y for b in ld.rail_repair_bands(sec, [s.id for s in segs]) for _x, y in b) == pytest.approx(0.0)


def test_slab_detail_width_follows_edge_annotation():
    sec = compute_section_model(T_BRIDGE)
    plan = compute_deck_plan_model(sec, None, span_lengths=[20.0])

    def width(*anns):
        return ld.annotation_slab_width(anns, plan)
    assert width(_ann(1, 'S1-L', x=0.0, width=0.3), _ann(2, 'S1-R', x=8.1, width=0.4)) == pytest.approx(0.4)
    assert width(_ann(1, 'S1-L', x=0.2, width=0.3)) == 0.0                 # 沒有緊貼橋緣
    assert width(_ann(1, '1S1-1', x=0.0, width=0.3)) == 0.0                # 未判讀為左／右端
    for merge in (False, True):
        d = ld.build_local_detail(ld.KEY_SLAB, sec, plan, merge_railing=merge, slab_width=0.3)
        assert max(x for x, _y in d.hatches[0]) == pytest.approx(0.3) and '30' in [h[5] for h in d.hdims]
        assert '90' in [h[5] for h in ld.build_local_detail(ld.KEY_SLAB, sec, plan, merge_railing=merge).hdims]
