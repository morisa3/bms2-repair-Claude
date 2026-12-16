"""以 ezdxf.addons.drawing.pyqt 將真實 DXF 模型空間 1:1 渲染為 Qt QImage（供「出圖排版預覽」所見即所得顯示）。

特色：
- 直接讀取 cad_export.build_preview_dxf_doc() 產生的記憶體內 DXF 文件，與最終匯出 ZWCAD 100% 同源。
- 內建日間白紙（自動將亮黃／亮青／亮綠轉為高對比墨色，確保 No.x 引線文字與 1D* 標籤清晰可讀）與夜間 CAD 黑底雙模式。
- 精準對齊頁面的 (page_ox, page_oy, sheet_width_m, sheet_height_m) 座標，與 SheetLayoutCanvas 1:1 重合。
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QGraphicsScene

from ..core.sheet_layout import SheetLayoutPlan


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


def render_dxf_page_image(
    doc,
    layout_plan: SheetLayoutPlan,
    page: int,
    width_px: int,
    height_px: int,
    *,
    dark: bool = False,
) -> QImage | None:
    """將 DXF 指定圖頁精準渲染成 width_px × height_px 的 QImage（失敗時安全回傳 None）。"""
    w_px = max(120, min(2400, int(width_px)))
    h_px = max(80, min(1800, int(height_px)))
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
                return _lighten_for_dark_bg(c) if dark else _darken_for_white_paper(c)

            def resolve_all(self, entity):
                props = super().resolve_all(entity)
                if getattr(props, 'color', None):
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
        scene = QGraphicsScene()
        backend = PyQtBackend(scene=scene)
        Frontend(ctx, backend, config=cfg).draw_layout(doc.modelspace())

        img = QImage(w_px, h_px, QImage.Format.Format_ARGB32)
        img.fill(QColor(bg_hex))

        pox, poy = layout_plan.model_origin_of_page(page)
        sw = max(1.0, float(layout_plan.sheet_width_m))
        sh = max(1.0, float(layout_plan.sheet_height_m))

        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        # PyQtBackend 以 DXF 原生 Y 軸向上建立 scene；先垂直翻轉畫家座標，讓 scene.render 將
        # (pox, poy) 精準對應圖片底部 (0, h_px)、(pox+sw, poy+sh) 精準對應圖片頂部 (w_px, 0)
        p.translate(0.0, float(h_px))
        p.scale(1.0, -1.0)
        scene.render(
            p,
            QRectF(0.0, 0.0, float(w_px), float(h_px)),
            QRectF(pox, poy, sw, sh),
            Qt.AspectRatioMode.IgnoreAspectRatio,
        )
        p.end()
        return img
    except Exception:
        return None
