"""排版預覽的字形：標楷體（kaiu.ttf）等舊式中文字型要執行字型內的指令，筆畫才會移到正確位置。

ezdxf 直接讀原始輪廓而不執行指令，結果是筆畫錯位、缺漏（「土」少一橫、「化」少一邊）；這類字型改由 FreeType 取得字形。
CAD 的標楷體也比 ezdxf 依大寫字母高度換算的大一成左右，預覽一併依 CAD 實測字寬縮放，斷行與超出範圍才看得出來。
只影響預覽畫面，DXF 內的文字與 CAD 顯示無關。
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..core.sheet_layout import KAIU_EM

log = logging.getLogger(__name__)

_FT_TRICKY = 1 << 13          # FT_FACE_FLAG_TRICKY：不執行指令就無法正確顯示的字型
_PPEM = 1024                  # 以大字級取輪廓，指令的整數格線誤差可忽略
_installed = False


def _face_of(renderer):
    """需要執行指令的字型回傳 FreeType face，其他字型（或沒有 FreeType）回傳 None。"""
    if hasattr(renderer, '_ft_face'):
        return renderer._ft_face
    face = None
    try:
        import freetype
        f = freetype.Face(renderer.font.reader.file.name)
        if f.face_flags & _FT_TRICKY:
            f.set_pixel_sizes(0, _PPEM)
            face = f
    except Exception as err:  # noqa: BLE001  沒有套件或字型讀不到時沿用原始輪廓
        log.warning('預覽字型無法使用 FreeType：%s', err)
    renderer._ft_face = face
    return face


def _hinted_path(renderer, face, char: str):
    """執行字型指令後的字形，單位與 ezdxf 的原始輪廓相同；字型沒有這個字時回傳 None。"""
    import freetype
    from ezdxf.fonts.glyphs import GlyphPath
    from ezdxf.path import Path
    name = renderer.cmap.get(ord(char))
    if name is None:
        return None
    # TARGET_MONO：完整執行水平與垂直方向的指令（一般模式會略過水平方向）
    face.load_glyph(renderer.font.getGlyphID(name), freetype.FT_LOAD_NO_BITMAP | freetype.FT_LOAD_TARGET_MONO)
    k = renderer.font['head'].unitsPerEm / (_PPEM * 64.0)
    path = Path()

    def pt(v):
        return v.x * k, v.y * k

    def move(a, _):
        if len(path):
            path.close_sub_path()
        path.move_to(pt(a))

    face.glyph.outline.decompose(None, move_to=move, line_to=lambda a, _: path.line_to(pt(a)),
                                 conic_to=lambda c, a, _: path.curve3_to(pt(a), pt(c)),
                                 cubic_to=lambda c1, c2, a, _: path.curve4_to(pt(a), pt(c1), pt(c2)))
    if len(path):
        path.close_sub_path()
    return GlyphPath(path)


def cad_measurements(renderer, measured):
    """標楷體：把字高基準改成 CAD 的比例（全形字寬＝字高 × KAIU_EM）；其他字型不變。"""
    try:
        name = Path(renderer.font.reader.file.name).name.lower()
    except AttributeError:
        return measured
    if not name.startswith(('kaiu', 'dfkai')):
        return measured
    em = renderer.get_glyph_width('國')
    return measured._replace(cap_height=em / KAIU_EM) if em > 0 else measured


def install():
    """讓 ezdxf 的 TrueType 字形改經上述處理（重複呼叫無妨）。"""
    global _installed
    if _installed:
        return
    _installed = True
    from ezdxf.fonts.ttfonts import TTFontRenderer
    original = TTFontRenderer.get_glyph_path

    def get_glyph_path(self, char: str):
        if char not in self._glyph_path_cache and (face := _face_of(self)) is not None:
            try:
                path = _hinted_path(self, face, char)
            except Exception as err:  # noqa: BLE001
                log.warning('字形 %r 讀取失敗：%s', char, err)
                path = None
            if path is not None:
                self._glyph_path_cache[char] = path
        return original(self, char)

    TTFontRenderer.get_glyph_path = get_glyph_path
    measure = TTFontRenderer._get_font_measurements
    TTFontRenderer._get_font_measurements = lambda self: cad_measurements(self, measure(self))
