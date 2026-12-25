"""v7.80.002：標楷體類字型要執行字型指令，排版預覽的筆畫才完整。"""
from __future__ import annotations

import pytest

pytest.importorskip('PySide6')
pytest.importorskip('freetype')

from PySide6.QtWidgets import QApplication, QGraphicsPathItem
from PySide6.QtCore import Qt

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib.tables.ttProgram import Program
def _rect(pen,x0,y0,x1,y1):
    pen.moveTo((x0,y0)); pen.lineTo((x0,y1)); pen.lineTo((x1,y1)); pen.lineTo((x1,y0)); pen.closePath()
def _make(path,family):
    fb=FontBuilder(1024,isTTF=True); names=['.notdef','A','x','p','space','tu']
    fb.setupGlyphOrder(names); fb.setupCharacterMap({65:'A',120:'x',112:'p',32:'space',0x571f:'tu'})
    g={}
    for n,box in (('.notdef',(50,0,450,700)),('A',(50,0,450,700)),('x',(50,0,450,480)),('p',(50,-200,450,480)),('space',None)):
        pen=TTGlyphPen(None); box and _rect(pen,*box); g[n]=pen.glyph()
    pen=TTGlyphPen(None); _rect(pen,100,0,900,80); _rect(pen,460,0,540,800); _rect(pen,100,0,700,80); t=pen.glyph()
    pr=Program(); # 第三筆（點 8~11）原本疊在底橫上，靠指令上移 400 單位、右移 100
    asm=['SVTCA[0]','PUSHB[ ]','8 9 10 11','PUSHB[ ]','4','SLOOP[ ]','PUSHW[ ]',str(400*64),'SHPIX[ ]','SVTCA[1]','PUSHB[ ]','8 9 10 11','PUSHB[ ]','4','SLOOP[ ]','PUSHW[ ]',str(100*64),'SHPIX[ ]']
    pr.fromAssembly(asm); t.program=pr; g['tu']=t
    fb.setupGlyf(g); fb.setupHorizontalMetrics({n:(1024 if n=='tu' else 512,50) for n in names}); fb.setupHorizontalHeader(ascent=880,descent=-200)
    fb.setupNameTable({'familyName':family,'styleName':'Regular'}); fb.setupOS2(); fb.setupPost()
    fb.font['maxp'].maxStackElements=64; fb.font['maxp'].maxSizeOfInstructions=100; fb.font['maxp'].maxZones=2; fb.save(path)


def _top_bar(path):
    """「土」第三筆的範圍。"""
    pts = [(round(v.x), round(v.y)) for v in path.control_vertices()][-5:]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def test_only_fonts_that_need_instructions(tmp_path):
    from ezdxf.fonts.ttfonts import TTFontRenderer
    from fontTools.ttLib import TTFont

    from bridgerepair.ui import cad_fonts
    cad_fonts.install()
    cad_fonts.install()
    _make(tmp_path / 'kai.ttf', 'DFKai-SB')
    _make(tmp_path / 'plain.ttf', 'Plain')
    kai, plain = (TTFontRenderer(TTFont(tmp_path / f)) for f in ('kai.ttf', 'plain.ttf'))
    assert _top_bar(kai.get_glyph_path('土')) == (150, 400, 750, 480)        # 上橫移到正確高度
    assert _top_bar(plain.get_glyph_path('土')) == (50, 0, 650, 80)          # 一般字型維持原始輪廓
    assert kai.get_glyph_width('土') == 1024 and len(kai.get_glyph_path(' ')) == 0
    assert kai.font_measurements == plain.font_measurements
    assert len(kai.get_glyph_path('缺')) > 0                                  # 字型沒有的字仍畫替代符號


def test_preview_text_fills_overlapping_strokes():
    _app = QApplication.instance() or QApplication([])
    import ezdxf

    from bridgerepair.core import sheet_layout as sl
    from bridgerepair.ui.cad_preview_render import build_page_scene
    doc = ezdxf.new()
    doc.modelspace().add_text('A1', height=2, dxfattribs={'insert': (10, 10)})
    sc = build_page_scene(doc, sl.SheetLayoutPlan(), 0)
    items = [i for i in sc._scene.items() if isinstance(i, QGraphicsPathItem)]
    assert items and all(i.path().fillRule() == Qt.FillRule.WindingFill and i.pen().widthF() < 0.5 for i in items)
