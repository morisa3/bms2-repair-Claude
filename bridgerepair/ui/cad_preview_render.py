"""以 ezdxf.addons.drawing.pyqt 將真實 DXF 模型空間 1:1 渲染為 Qt QImage（供「出圖排版預覽」所見即所得顯示）。

特色：
- 直接讀取 cad_export.build_preview_dxf_doc() 產生的記憶體內 DXF 文件，與最終匯出 ZWCAD 100% 同源。
- 內建日間白紙（自動將亮黃／亮青／亮綠轉為高對比墨色，確保 No.x 引線文字與 1D* 標籤清晰可讀）與夜間 CAD 黑底雙模式。
- 精準對齊頁面的 (page_ox, page_oy, sheet_width_m, sheet_height_m) 座標，與 SheetLayoutCanvas 1:1 重合。
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsScene

from ..core.sheet_layout import SheetLayoutPlan
from . import cad_fonts

log = logging.getLogger(__name__)
_TEXT_TYPES = ('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF')


def _darken_for_white_paper(hex_color: str) -> str:
    """白紙模式下將傳統黑底 CAD 的高亮度顏色（黃 #ffff00、青 #00ffff、亮綠 #00ff00、白 #ffffff）壓深提高對比。"""
    s = str(hex_color or '').strip()
    if len(s) not in (7, 9) or not s.startswith('#'):
        return hex_color
    try:
        r = int(s[1:3], 16)
        g = int(s[3:5], 16)
        b = int(s[5:7], 16)
    except ValueError:
        return hex_color
    alpha = s[7:9] if len(s) == 9 else ''
    # 純白／極淺灰 → 深墨灰
    if r >= 230 and g >= 230 and b >= 230:
        return f'#111827{alpha}'
    # 亮黃（圖層 '2'：結構線與 No.x 引線說明）→ 深炭藍黑，白紙上最清晰
    if r >= 210 and g >= 200 and b <= 90:
        return f'#1e293b{alpha}'
    # 亮青（圖層 '4'：輔助線／投影虛線）→ 深海藍
    if r <= 80 and g >= 200 and b >= 200:
        return f'#0369a1{alpha}'
    # 亮綠（圖層 '3'：舊版主梁）→ 深翠綠
    if r <= 80 and g >= 200 and b <= 80:
        return f'#15803d{alpha}'
    # 純藍（圖層 '5'/'4'/'3'：基本圖面線條）→ 白紙上深工程藍
    if r <= 40 and g <= 40 and b >= 200:
        return f'#1d4ed8{alpha}'
    return hex_color


def _exact_color(entity) -> bool:
    """指定全彩的填色與文字照原色顯示（例如淺灰底、色塊上的白字），不為了看得清楚而加深。"""
    return entity.dxftype() in ('HATCH', 'SOLID', 'TEXT') and entity.dxf.hasattr('true_color')


def _lighten_for_dark_bg(hex_color: str) -> str:
    """黑底 CAD 模式下將純藍 #0000ff 提亮為清晰工程藍 #3b82f6。"""
    s = str(hex_color or '').strip()
    if len(s) not in (7, 9) or not s.startswith('#'):
        return hex_color
    try:
        r, g, b = int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
    except ValueError:
        return hex_color
    alpha = s[7:9] if len(s) == 9 else ''
    if r <= 40 and g <= 40 and b >= 200:
        return f'#3b82f6{alpha}'
    return hex_color


@lru_cache(maxsize=48)
def _photo(path: str, _mtime: float, _size: int) -> QImage | None:
    from ..core.cad_photos import load_thumbnail
    try:
        im = load_thumbnail(path)
    except Exception:  # noqa: BLE001  損壞或不支援的格式：預覽留空框
        return None
    return QImage(im.tobytes(), im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()


def _load_photos(photos) -> list[tuple[QImage, QRectF]]:
    """[(影像, 模型空間範圍)]，與 DXF 相同等比置中於框內。"""
    from ..core.cad_photos import fit_in_box

    def load(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return _photo(path, st.st_mtime, st.st_size)

    photos = list(photos or ())
    if not photos:
        return []
    out = []
    with ThreadPoolExecutor(min(4, len(photos))) as pool:       # 解碼最花時間，同時進行
        images = list(pool.map(load, [path for path, _box in photos]))
    for img, (_path, (bx, by, bw, bh)) in zip(images, photos, strict=True):
        if img is not None:
            dx, dy, w, h = fit_in_box(img.width(), img.height(), bw, bh)
            out.append((img, QRectF(bx + dx, by + dy, w, h)))
    return out


class PageScene:
    """一張圖頁的向量圖面：畫一次 DXF 後，可依任何大小、任何範圍重複輸出，放大檢視仍清晰。"""

    def __init__(self, scene: QGraphicsScene, source: QRectF, background: str, photos: list[tuple[QImage, QRectF]] = ()):
        self._scene, self._source, self._bg, self._photos = scene, source, background, list(photos)

    def render(self, w_px: int, h_px: int, part: QRectF | None = None) -> QImage:
        """part＝要輸出的範圍（整張圖紙為 0～1，y 由上往下）；預設整張。"""
        part = part or QRectF(0.0, 0.0, 1.0, 1.0)
        src = self._source
        img = QImage(max(1, w_px), max(1, h_px), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(self._bg))
        p = QPainter(img)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        # 照片在最底層，框線、指北針與文字畫在上面
        sx, sy = img.width() / (part.width() * src.width()), img.height() / (part.height() * src.height())
        left, top = src.x() + part.x() * src.width(), src.y() + (1.0 - part.y()) * src.height()
        for photo, box in self._photos:
            to = QRectF((box.x() - left) * sx, (top - box.y() - box.height()) * sy, box.width() * sx, box.height() * sy)
            if not to.intersects(QRectF(0.0, 0.0, img.width(), img.height())):
                continue
            if to.width() < photo.width():      # 縮小時先平滑縮圖，避免鋸齒
                photo = photo.scaled(max(1, round(to.width())), max(1, round(to.height())), Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            p.drawImage(to, photo)
        # PyQtBackend 以 DXF 原生 Y 軸向上建立 scene；先垂直翻轉畫家座標，圖紙底部才會對應圖片底部
        p.translate(0.0, float(img.height()))
        p.scale(1.0, -1.0)
        self._scene.render(
            p, QRectF(0.0, 0.0, float(img.width()), float(img.height())),
            QRectF(src.x() + part.x() * src.width(), src.y() + (1.0 - part.y() - part.height()) * src.height(),
                   part.width() * src.width(), part.height() * src.height()),
            Qt.AspectRatioMode.IgnoreAspectRatio,
        )
        p.end()
        return img


def build_page_scene(doc, layout_plan: SheetLayoutPlan, page: int, *, dark: bool = False, only=None, photos=None, cad_text: bool = False) -> PageScene | None:
    """建立指定圖頁的向量圖面（失敗時回傳 None）。only＝篩選函式，略過其他圖頁的圖元以加快速度；photos＝cad_export.page_photos()；cad_text＝公司既有圖檔，字型、換行與箭頭另依 CAD 規則處理（見 cad_text.py）。"""
    try:
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
        from ezdxf.addons.drawing.pyqt import PyQtBackend
    except Exception:
        return None

    try:
        class _PreviewContext(RenderContext):
            def resolve_color(self, entity, *, resolved_layer=None):
                c = super().resolve_color(entity, resolved_layer=resolved_layer)
                if _exact_color(entity):
                    return c
                return _lighten_for_dark_bg(c) if dark else _darken_for_white_paper(c)

            def resolve_all(self, entity):
                props = super().resolve_all(entity)
                if getattr(props, 'color', None) and not _exact_color(entity):
                    props.color = _lighten_for_dark_bg(props.color) if dark else _darken_for_white_paper(props.color)
                return props

            def resolve_aci_color(self, aci, resolved_layer):
                c = super().resolve_aci_color(aci, resolved_layer)
                return _lighten_for_dark_bg(c) if dark else _darken_for_white_paper(c)

        ctx = _PreviewContext(doc)
        bg_hex = '#111827' if dark else '#ffffff'
        cfg = Configuration(
            background_policy=BackgroundPolicy.CUSTOM if dark else BackgroundPolicy.WHITE,
            custom_bg_color=bg_hex,
            color_policy=ColorPolicy.COLOR,
            min_lineweight=0.14,
        )
        cad_fonts.install()
        frontend = Frontend
        if cad_text:
            from . import cad_text as ct
            ct.setup_context(ctx, doc)
            frontend = ct.CadFrontend

        class _Backend(PyQtBackend):
            def set_item_data(self, item, entity_handle):
                super().set_item_data(item, entity_handle)
                if isinstance(item, QGraphicsPathItem) and self.current_entity is not None and self.current_entity.dxftype() in _TEXT_TYPES:
                    path = item.path()                          # 字形筆畫會互相交疊，交疊處要填滿（預設的奇偶規則會挖空）
                    path.setFillRule(Qt.FillRule.WindingFill)
                    item.setPath(path)
                    pen = item.pen()
                    pen.setWidthF(0.35)                         # 外框線只略為加深；太粗會讓小字的筆畫糊在一起
                    item.setPen(pen)

        scene = QGraphicsScene()
        backend = _Backend(scene=scene)
        frontend(ctx, backend, config=cfg).draw_layout(doc.modelspace(), filter_func=only)
        scene.setBackgroundBrush(QBrush(Qt.BrushStyle.NoBrush))         # 底色與照片由 PageScene.render 先畫

        pox, poy = layout_plan.model_origin_of_page(page)
        return PageScene(scene, QRectF(pox, poy, max(1.0, float(layout_plan.sheet_width_m)), max(1.0, float(layout_plan.sheet_height_m))), bg_hex,
                         _load_photos(photos))
    except Exception:  # noqa: BLE001  預覽失敗不影響匯出
        log.exception('圖頁預覽繪製失敗')
        return None


def render_dxf_page_image(doc, layout_plan: SheetLayoutPlan, page: int, width_px: int, height_px: int, *, dark: bool = False) -> QImage | None:
    """將 DXF 指定圖頁輸出成圖片（失敗時安全回傳 None）。"""
    scene = build_page_scene(doc, layout_plan, page, dark=dark)
    if scene is None:
        return None
    return scene.render(max(120, min(4800, int(width_px))), max(80, min(3600, int(height_px))))
