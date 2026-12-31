"""公司既有圖檔（ST、T、M 標準圖）的預覽繪圖：字型、換行與引線箭頭依 CAD 的規則處理。

ezdxf 直接畫這類圖檔有幾處與 CAD 不同，這裡逐一補上，只影響預覽、不改圖檔：
- 文字內指定的「標楷體」「DFKai-SB」與 SHX 大字體在 ezdxf 找不到對應檔案，會畫成方框 → 一律改用標楷體；字型缺的字由其他字型補。
- 多行文字只在空白處換行 → 中文字之間也可換行，句讀不放行首。
- 同一行縮小的文字被對齊到行頂 → 對齊到行底。
- 引線第一段不到箭頭長度兩倍時，CAD 不畫箭頭；標註型式沒有寫箭頭大小時，CAD 用 0.18。
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from ezdxf import ARROWS
from ezdxf.addons.drawing import Frontend
from ezdxf.addons.drawing.mtext_complex import ComplexMTextRenderer
from ezdxf.fonts import fonts
from ezdxf.fonts.glyphs import GlyphPath
from ezdxf.fonts.ttfonts import TTFontRenderer
from ezdxf.math import Matrix44, Vec3
from ezdxf.render.abstract_mtext_renderer import column_heights, make_default_tab_stops, new_paragraph, super_glue
from ezdxf.tools import text_layout as tl
from ezdxf.tools.text import MTextParser, TokenType, valid_text_height

from . import cad_fonts

log = logging.getLogger(__name__)

KAI_EM = 1.4142             # 標楷體全形字寬／字高（由公司圖檔中置中文字的起點反算，每一個都相同；半形為一半）
SHX_EM = 1.15               # SHX 大字體的全形字寬／字高
SLACK = 0.3                 # 換行寬度的容許量（× 字高）：CAD 以筆畫外緣計寬，行末字的留白可超出文字框
DEFAULT_ARROW = 0.18        # DIMASZ 沒有寫入圖檔時的 CAD 預設值
KAI, SHX, _MARK = 'bms-kai.ttf', 'bms-shx.ttf', 'bms-font-'
_KAI_FILES = ('kaiu.ttf', 'mingliu.ttc', 'msjh.ttc', 'wqy-zenhei.ttc', 'NotoSansCJK-Regular.ttc')
_KAI_NAMES = {'標楷體', 'dfkai-sb', 'biaukai', 'kaiu', 'kaiu.ttf'}
_BACKUP = ('mingliu.ttc', 'msjh.ttc', 'arial.ttf', 'seguisym.ttf', 'NotoSansCJK-Regular.ttc', 'wqy-zenhei.ttc', 'DejaVuSans.ttf')
_ALIKE = {'∅': 'Ø', '⌀': 'Ø', 'ø': 'Ø', '－': '-', '～': '~', '㎡': 'm', '\u00a0': ' '}
_NO_START = set('，。、；：！？）」』】〕》〉％…,.;:!?)]}%')
_NO_END = set('（「『【〔《〈([{')


def _wide(ch: str) -> bool:
    return ord(ch) > 0x2E7F


@lru_cache(maxsize=None)
def _full_width(ch: str) -> bool:
    """標楷體佔全形寬的字：中文，以及 Big5 收錄的符號（φ、≧、□、±…）；² ³ 等不在 Big5 內的是半形。"""
    if ord(ch) < 0x7F:
        return False
    try:
        return _wide(ch) or len(ch.encode('cp950')) == 2
    except UnicodeEncodeError:
        return False


def _available(names) -> str:
    return next((n for n in names if fonts.font_manager.has_font(n)), '')


class CadGlyphs(TTFontRenderer):
    """依 CAD 比例縮放的字形；字型沒有的字改用其他字型。em＝全形字寬／字高（0＝照字型本身）。"""

    def __init__(self, font, em: float, monospaced: bool):
        self._em, self._mono, self._backup = em, monospaced, None
        super().__init__(font)
        if em > 0:
            self._full = self._plain_width('國') or font['head'].unitsPerEm
            self.font_measurements = self.font_measurements._replace(cap_height=self._full / em, baseline=0.0)
            self._glyph_width_cache.clear()
            self.space_width = self.get_glyph_width(' ')

    def _has(self, ch: str) -> bool:
        return ord(ch) in self.cmap

    def _plain_width(self, ch: str) -> float:
        return float(self.get_generic_glyph(ch).width) if self._has(ch) else 0.0

    def _other(self, ch: str):
        """有這個字的其他字型；都沒有時回傳 None。"""
        if self._backup is None:
            self._backup = []
            for name in (_available(_KAI_FILES), *_BACKUP):
                if name and fonts.font_manager.has_font(name):
                    try:
                        r = TTFontRenderer(fonts.font_manager.get_ttf_font(name))
                    except Exception:  # noqa: BLE001  這個字型不能用就換下一個
                        continue
                    self._backup.append(r)
        return next((r for r in self._backup if ord(ch) in r.cmap), None)

    def _resolve(self, ch: str) -> tuple[object, str, float]:
        """(字形來源, 字元, 換算到本字型單位的倍率)。"""
        if self._has(ch) or getattr(self, '_full', None) is None and self._em > 0:
            return None, ch, 1.0
        if (alt := _ALIKE.get(ch)) and self._has(alt):
            return None, alt, 1.0
        other = self._other(ch)
        if other is None:
            return None, ch, 1.0
        if self._em > 0:
            return other, ch, self._full / other.font['head'].unitsPerEm
        return other, ch, self.font_measurements.cap_height / other.font_measurements.cap_height

    def get_glyph_path(self, ch: str) -> GlyphPath:
        if ch in self._glyph_path_cache:
            return self._glyph_path_cache[ch].clone()
        src, c, k = self._resolve(ch)
        path = super().get_glyph_path(c) if src is None else src.get_glyph_path(c)
        natural = (self._plain_width(c) if src is None else src.get_glyph_width(c)) * k
        kx = k
        if getattr(self, '_full', None) and self._mono and natural > 0 and not (src is None and natural == self.get_glyph_width(ch)):
            kx = k * min(1.0, self.get_glyph_width(ch) / natural)       # 替代字型的英數字較寬時壓到半形寬
        if len(path) and (k != 1.0 or kx != 1.0):
            path.transform_inplace(Matrix44.scale(kx, k, 1.0))
        self._glyph_path_cache[ch] = path
        return path.clone()

    def get_glyph_width(self, ch: str) -> float:
        if ch in self._glyph_width_cache:
            return self._glyph_width_cache[ch]
        if getattr(self, '_full', None) and self._mono:
            w = self._full if _full_width(ch) else self._full / 2.0
        else:
            src, c, k = self._resolve(ch)
            w = self._plain_width(c) if src is None else src.get_glyph_width(c) * k
        self._glyph_width_cache[ch] = w
        return w


_installed = False


def _install():
    """讓 ezdxf 認得本模組的字型名稱（bms-…），其他字型不變。"""
    global _installed
    if _installed:
        return
    _installed = True
    cad_fonts.install()
    original = fonts.TrueTypeFont.create_cache

    def create_cache(self, ttf: str):
        key = Path(ttf).name.lower()
        if not key.startswith('bms-'):
            return original(self, ttf)
        if key not in self._glyph_caches:
            if key in (KAI, SHX):
                font = fonts.font_manager.get_ttf_font(_available(_KAI_FILES) or fonts.font_manager.fallback_font_name())
                self._glyph_caches[key] = CadGlyphs(font, KAI_EM if key == KAI else SHX_EM, True)
            else:
                self._glyph_caches[key] = CadGlyphs(fonts.font_manager.get_ttf_font(key.removeprefix(_MARK)), 0.0, False)
        return self._glyph_caches[key]

    fonts.TrueTypeFont.create_cache = create_cache


def _face(file: str) -> fonts.FontFace:
    return fonts.FontFace(filename=file, family=file)


def family_font(family: str, bold: bool = False) -> str:
    """文字內以名稱指定的字型 → 預覽用的字型檔。"""
    name = family.lstrip('@').strip()
    if not name or name.lower() in _KAI_NAMES or any(_wide(c) for c in name):
        return KAI
    if name.lower().endswith('.shx') or ',' in name:
        return SHX
    found = fonts.font_manager.find_best_match(family=name, weight=700 if bold else 400)
    if found is not None and found.family.lower() == name.lower() and Path(found.filename).suffix.lower() in ('.ttf', '.ttc', '.otf'):
        return _MARK + found.filename
    return KAI


def style_font(style) -> str:
    """文字型式 → 預覽用的字型檔；SHX（含大字體）與 TrueType 的字寬不同，分開處理。"""
    file = Path(str(style.dxf.font or '').replace('\\', '/')).name
    if not file:
        family, _i, bold = style.get_extended_font_data()
        return family_font(family, bold)
    if Path(file).suffix.lower() in ('.ttf', '.ttc', '.otf'):
        return KAI if file.lower() in _KAI_NAMES or not fonts.font_manager.has_font(file) else _MARK + file
    return SHX


class _Rigid(tl.RigidConnection):
    """不可分開的一組文字；大小不同時對齊行底（ezdxf 原本對齊行頂）。"""

    def place(self, x: float, y: float):
        tl.ContentCell.place(self, x, y)
        h = self.total_height
        for cell in self._cells:
            cell.place(x, y + tl.vertical_cell_shift(cell, h))
            x += cell.total_width


def _units(text: str) -> list[str]:
    """可分行的最小單位：每個中文字一個，連續英數字一個；行首行尾禁則的標點併入相鄰的字。"""
    out: list[str] = []
    for ch in text:
        if out and (ch in _NO_START or out[-1][-1] in _NO_END or not _wide(ch) and not _wide(out[-1][-1])):
            out[-1] += ch
        else:
            out.append(ch)
    return out


class CadMText(ComplexMTextRenderer):
    """多行文字：字型對應、中文換行。"""

    def get_font(self, ctx):
        return super_font(self._font_cache, ctx)

    def new_text_properties(self, properties, ctx):
        props = super().new_text_properties(properties, ctx)
        props.font = _face(ctx_font(ctx))
        return props

    def layout_engine(self, mtext) -> tl.Layout:
        cap = valid_text_height(mtext.dxf.char_height)
        ctx = self.make_mtext_context(mtext)
        paragraphs, cells, last = [], [], ''             # [(內容, 格式)]；None＝換欄
        group: list[tl.Cell] = []

        def close():
            nonlocal last
            if group:
                cells.append(_Rigid(list(group)) if len(group) > 1 else group[0])
                group.clear()
            last = ''

        def add(cell, first: str, end: str):
            nonlocal last
            if last and (_wide(last) or _wide(first)) and first not in _NO_START and last not in _NO_END:
                close()
                cells.append(tl.Space(width=0.0, min_width=0.0, max_width=0.0))
            elif group:
                group.append(super_glue())
            group.append(cell)
            last = end

        for token in MTextParser(mtext.all_columns_raw_content(), ctx):
            ctx, kind = token.ctx, token.type
            if kind == TokenType.WORD:
                for unit in _units(token.data):
                    add(self.word(unit, ctx), unit[0], unit[-1])
                continue
            if kind == TokenType.STACK:
                add(self.fraction(token.data, ctx), 'x', 'x')
                continue
            close()
            if kind in (TokenType.NEW_PARAGRAPH, TokenType.NEW_COLUMN):
                paragraphs.append((list(cells), ctx))
                cells.clear()
                if kind == TokenType.NEW_COLUMN:
                    paragraphs.append(None)
            elif kind == TokenType.SPACE:
                cells.append(self.space(ctx))
            elif kind == TokenType.NBSP:
                cells.append(self.non_breaking_space(ctx))
            elif kind == TokenType.TABULATOR:
                cells.append(self.tabulator(ctx))
        close()
        if cells:
            paragraphs.append((list(cells), ctx))

        width = mtext.dxf.get('width', 0.0)
        if width < 1e-6:                                 # 沒有設定寬度＝不換行，以最長一行為寬
            width = max((sum(c.total_width for c in p[0]) + (abs(p[1].paragraph.left) + abs(p[1].paragraph.indent)) * cap for p in paragraphs if p), default=cap) * 1.001 + cap * 0.01
        else:
            width += SLACK * cap
        layout, bg = tl.Layout(width=width), self.make_bg_renderer(mtext)
        if mtext.has_columns:
            cols = mtext.columns
            for height in column_heights(cols):
                layout.append_column(width=cols.width, height=height, gutter=cols.gutter_width, renderer=bg)
        else:
            layout.append_column(renderer=bg)
        stops = make_default_tab_stops(cap, width)
        for p in paragraphs:
            if p is None:
                layout.next_column()
            else:
                layout.append_paragraphs([new_paragraph(p[0], p[1], cap, mtext.dxf.line_spacing_factor, width, stops)])
        return layout


def ctx_font(ctx) -> str:
    face = ctx.font_face
    if face.filename.startswith('bms-'):
        return face.filename
    return family_font(face.family, face.weight >= 700)


def super_font(cache: dict, ctx):
    key = (ctx_font(ctx), ctx.cap_height, ctx.width_factor)
    if key not in cache:
        cache[key] = fonts.make_font(*key)
    return cache[key]


def setup_context(ctx, doc):
    """RenderContext 的文字型式改用預覽字型。"""
    _install()
    from ezdxf.lldxf.validator import make_table_key
    for style in doc.styles:
        ctx.fonts[make_table_key(style.dxf.name)] = _face(style_font(style))


class CadFrontend(Frontend):
    def draw_mtext_entity(self, entity, properties):
        try:
            align = tl.LayoutAlignment(entity.dxf.attachment_point)
            engine = CadMText(self.ctx, self.pipeline, properties).layout_engine(entity)
            engine.place(align=align)
            engine.render(entity.ucs().matrix)
        except Exception as err:  # noqa: BLE001  少數特殊格式沿用 ezdxf 的畫法
            log.warning('多行文字改用一般方式繪製：%s', err)
            super().draw_mtext_entity(entity, properties)

    def draw_composite_entity(self, entity, properties):
        if entity.dxftype() == 'LEADER':
            self.draw_entities(leader_parts(entity))
            return
        super().draw_composite_entity(entity, properties)


def leader_parts(e) -> list:
    """引線的線段與箭頭；第一段太短時不畫箭頭（與 CAD 相同）。"""
    pts = Vec3.list(e.vertices)
    if len(pts) < 2:
        return []
    ov = e.override()
    size = ov.get('dimasz', None)
    missing = size is None
    size = (DEFAULT_ARROW if missing else size) * (ov.get('dimscale', 1.0) or 1.0)
    arrow, short = e.dxf.has_arrowhead, pts[0].distance(pts[1]) < 2.0 * size
    if not arrow or not (short or missing):
        return list(e.virtual_entities())
    e.dxf.has_arrowhead = 0
    try:
        parts = list(e.virtual_entities())
    finally:
        e.dxf.has_arrowhead = arrow
    if not short and parts:
        name = ov.get('dimldrblk', '') or ''
        attribs = {k: parts[0].dxf.get(k) for k in ('layer', 'color') if parts[0].dxf.hasattr(k)}
        parts += ARROWS.virtual_entities(name=name, insert=pts[0], size=size, rotation=(pts[0] - pts[1]).angle_deg, dxfattribs=attribs)
    return parts
