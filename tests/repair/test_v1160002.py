"""11.60.002：每一種圖頁右下角都有技師執業圖記欄；圖框檔內已有時不重複畫。"""
import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment as Al

from bridgerepair.core import cover_sheet as cs, title_frame as tf
from bridgerepair.core.budget import drawing, model as m
from bridgerepair.core.cad.constants import FRAME_LAYER
from bridgerepair.core.cad_export import build_preview_dxf_doc
from tests.repair.test_v730 import _rows
from tests.repair.test_v1000 import project
from tests.repair.test_v1140 import _frame_file


def _seals(doc):
    return [e for e in doc.modelspace().query('TEXT') if e.dxf.text == tf.SEAL_TEXT[0]]


def _frames(tmp_path):
    plain = _frame_file(tmp_path / 'a.dxf')
    doc = ezdxf.readfile(plain)
    doc.modelspace().add_text(tf.SEAL_TEXT[0], height=.4).set_placement(tf.SEAL_TEXT[1:3], align=Al.MIDDLE_CENTER)
    doc.saveas(tmp_path / 'b.dxf')
    return None, tf.ActiveFrame(tf.load(plain)), tf.ActiveFrame(tf.load(tmp_path / 'b.dxf'))


@pytest.mark.parametrize('i', (0, 1, 2))
def test_every_cover_page_has_one_seal(tmp_path, i):
    doc, sheets = cs.draw_cover(_rows(3), cs.CoverState(), frame=_frames(tmp_path)[i])
    seals = _seals(doc)
    assert len(seals) == len(sheets.codes) == 7 and {e.dxf.layer for e in seals} == {FRAME_LAYER}
    for p, e in enumerate(seals):
        ox, oy = sheets.frame_point(p)
        assert (e.dxf.align_point.x - ox, e.dxf.align_point.y - oy) == pytest.approx(tf.SEAL_TEXT[1:3], abs=.02)


@pytest.mark.parametrize('n', (3, 14, 40))
def test_cover_content_stays_clear_of_the_seal(n):
    doc, sheets = cs.draw_cover(_rows(n), cs.CoverState())
    x0, _y0, _x1, y1 = tf.SEAL_CELL
    for it in sheets.items:
        ox, oy = sheets.frame_point(it.page)
        assert it.box[2] - ox <= x0 or it.box[1] - oy >= y1 - .1, it.key            # A-6 照公司圖檔，圖說緊貼圖記欄上緣


def test_bridge_and_list_pages_have_the_seal(tmp_path):
    doc, plan = build_preview_dxf_doc(None, '甲橋', {}, include_location=False, include_photos=False)
    assert len(_seals(doc)) == max(1, plan.page_count)
    b = m.BridgeBudget(days=4, direct=[m.Row(f'工項{i}', '1', str(i)) for i in range(70)])
    doc, _plan, pages = drawing.preview_doc(drawing.list_table('甲橋', b, project('北港')))
    assert len(pages) > 1 and len(_seals(doc)) == len(pages)
    top = tf.SEAL_CELL[3] - tf.CORNER[1]
    ys = [y for e in doc.modelspace() if e.dxf.layer == drawing.LINE and e.dxftype() == 'LINE' for y in (e.dxf.start.y, e.dxf.end.y)]
    origins = [_plan.model_origin_of_page(p)[1] for p in pages]
    assert all(y - max(o for o in origins if o <= y) > top for y in ys)                 # 表格不蓋到圖記欄
