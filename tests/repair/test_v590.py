"""v5.90：平面圖點選橋面板懸臂端、重新匯出時清除 cad_export 舊照片。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bridgerepair.core import cad_export, folders, workspace
from bridgerepair.core.annotations import detect_plan_component
from bridgerepair.core.cad import package
from bridgerepair.core.component_pick import plan_component_shapes, shape_at
from bridgerepair.core.diaphragm import compute_deck_plan_model
from bridgerepair.core.section import compute_section_model


def _bridge(cant):
    return {'spans': '1', 'length': '15', 'full_width': str(round(3 * 0.4 + 2 * 2.0 + 2 * cant, 2)), 'girder_type': 'T型梁',
            'girder_material': '鋼筋混凝土', 'girder_count': '3', 'girder_height': '1.0', 'girder_width': '0.4',
            'cantilever_width': str(cant), 'inner_slab_width': '2.0', 'deck': '0.2'}


@pytest.mark.parametrize('cant', [1.0, 0.3, 0.11])
def test_cantilever_is_pickable_and_detected(cant):
    pm = compute_deck_plan_model(compute_section_model(_bridge(cant)), None)
    left, right = min(g.x_left for g in pm.girders), max(g.x_right for g in pm.girders)
    width = pm.full_width_m
    assert left == pytest.approx(cant, abs=0.02)
    shapes = plan_component_shapes(pm, 1.0)
    for code, x0, x1 in (('S1-L', 0.0, left), ('S1-R', right, width)):
        s = shape_at(shapes, (x0 + x1) / 2, 4.0)
        assert s.code == code and s.bbox()[2] == pytest.approx(x1 - x0)
        assert detect_plan_component(pm, x0, 3.0, x1 - x0, 2.0) == code
    # 主梁不受影響；點在橋面板外緣旁只有指定容許距離時才算
    assert shape_at(shapes, pm.girders[0].center_x, 4.0).code == '1G1'
    assert detect_plan_component(pm, pm.girders[0].x_left, 3.0, 0.4, 2.0) == '1G1'
    assert shape_at(shapes, -0.1, 4.0) is None
    assert shape_at(shapes, -0.1, 4.0, (0.2, 0.2)).code == 'S1-L'
    assert shape_at(shapes, -0.3, 4.0, (0.2, 0.2)) is None


def test_pick_narrow_cantilever_by_mouse_and_keep_mode_on_miss():
    from bridgerepair.ui.diagram_tabs import TAB_PLAN
    from bridgerepair.ui.section_diagram import SectionDiagramWidget
    QApplication.instance() or QApplication([])
    sec = compute_section_model(_bridge(0.11))
    w = SectionDiagramWidget()
    w.set_model(sec)
    w.set_plan_model(compute_deck_plan_model(sec, None), span_lengths=[15.0])
    w.resize(1300, 850)
    w.show()
    w.show_tab(TAB_PLAN)
    QApplication.processEvents()
    c = w.plan_canvas
    c.repaint()
    w.start_component_pick()
    click = lambda x, y: QTest.mouseClick(c, Qt.LeftButton, pos=c.overlay.transform().to_px(x, y).toPoint())
    n = len(w._annotations)
    click(-1.0, 4.0)
    assert len(w._annotations) == n and c.overlay.is_pick_mode()          # 點空：不新增、不必重按按鈕
    click(0.05, 4.0)
    a = w._annotations[-1]
    assert a.component_code == 'S1-L' and a.x == 0.0 and a.shape_valid and not c.overlay.is_pick_mode()
    w.close()


@pytest.fixture
def exported(tmp_path):
    from PIL import Image
    work = tmp_path / 'work'
    folders.ensure(work)
    photo = work / folders.OTHER / '01.橋頭近照.jpg'
    photo.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (400, 300), '#778899').save(photo)
    data = workspace.load(work)
    out = tmp_path / 'repair' / 'cad_export'

    def run():
        return cad_export.export_zwcad_package(data, '測試橋', _bridge(1.0), export_dir=out)
    return run, out / 'images', data.work_cad_export_dir() / 'images'


def _names(d):
    return sorted(p.name for p in d.iterdir())


def test_reexport_removes_old_images(exported):
    run, main, backup = exported
    run()
    first = _names(main)
    assert first and _names(backup) == first
    for d in (main, backup):
        (d / '20200101000000_01_舊照片.jpg').write_bytes(b'x')
        (d / '20200101000000_02_唯讀.jpg').write_bytes(b'x')
        (d / '20200101000000_02_唯讀.jpg').chmod(0o444)
    res = run()
    assert res.stale_images == [] and not any('舊照片' in n or '唯讀' in n for n in _names(main) + _names(backup))
    assert len(_names(main)) == len(first) and _names(backup) == _names(main)


@pytest.mark.skipif(os.name != 'nt', reason='檔案占用為 Windows 行為')
def test_locked_old_image_is_reported_then_removed(exported):
    run, main, _ = exported
    run()
    old = main / '20200101000000_01_舊照片.jpg'
    old.write_bytes(b'x')
    with open(old, 'rb'):
        assert run().stale_images == [old] and old.exists()
    assert package.remove_files([old]) == [] and not old.exists()


def test_failed_export_keeps_previous_images(exported, monkeypatch):
    from ezdxf.document import Drawing
    run, main, _ = exported
    run()
    before = set(_names(main))

    def fail(*_a, **_k):
        raise PermissionError('DXF 開啟中')
    monkeypatch.setattr(Drawing, 'saveas', fail)
    with pytest.raises(PermissionError):
        run()
    assert before <= set(_names(main))
