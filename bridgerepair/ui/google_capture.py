"""Google 地圖位置圖截圖：依總表／系統讀到的 GPS 座標直接開啟 Google 地圖，不需登入 BMS2，也不需要 Google 帳號或金鑰。

沿用 GIS 截圖視窗的版面、紅框與存檔方式；差別只在地圖來源。地圖放在內嵌框（Google 的「嵌入地圖」頁），
座標處有紅色圖標；截圖右下角保留「© Google」來源標示。
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QPainter

from .gis_capture import GisCaptureDialog, GisError
from .wheel_guard import WheelSafeCombo

MAP_URL = 'https://maps.google.com/maps?q={lat},{lng}&ll={lat},{lng}&z={zoom}&t={kind}&hl=zh-TW&output=embed'
MAP_KINDS = (('m', '一般地圖'), ('k', '衛星影像（含路名）'))

WRAPPER = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>html,body{{margin:0;height:100%;overflow:hidden}}
iframe{{border:0;width:100vw;height:100vh;display:block}}
#bf-crop{{position:fixed;pointer-events:none;z-index:9;border:2px dashed #e00;box-sizing:border-box;
left:{left}px;top:{top}px;width:{width}px;height:{height}px}}</style></head>
<body><iframe id="bf-map" name="bf-map" src="{url}"></iframe><div id="bf-crop"></div></body></html>"""

# 在地圖框內執行：確認地圖已畫出（圖磚載入完成），並隱藏左上資訊卡與縮放鈕
MAP_READY_JS = """(() => { try {
  if (!document.getElementById('bf-hide')) {
    const s = document.createElement('style'); s.id = 'bf-hide';
    s.textContent = '.place-card,.gmnoprint,.gm-fullscreen-control,.gm-svpc,.gm-bundled-control{display:none !important}';
    (document.head || document.documentElement).appendChild(s);
  }
  const imgs = [...document.querySelectorAll('.gm-style img')].filter(i => i.src.startsWith('http'));
  return !!document.querySelector('.gm-style') && (imgs.length > 0 || !!document.querySelector('.gm-style canvas'))
    && imgs.every(i => i.complete);
} catch (e) { return false; } })()"""


class GoogleMapCaptureDialog(GisCaptureDialog):
    """以座標開啟 Google 地圖截圖；auto=True 時地圖載入完成即自動截圖。"""

    def __init__(self, profile, lat: float, lng: float, dest, *, kind: str = 'm', url: str = MAP_URL, **options):
        super().__init__(profile, options.pop('inventory_id', ''), dest, **options)
        self.lat, self.lng, self.kind, self.map_url = float(lat), float(lng), kind, url
        self.setWindowTitle(self.windowTitle().replace('GIS 位置圖', 'Google 地圖位置圖'))
        self.kind_box = WheelSafeCombo()
        for key, name in MAP_KINDS:
            self.kind_box.addItem(name, key)
        self.kind_box.setCurrentIndex(max(0, self.kind_box.findData(kind)))
        self.kind_box.currentIndexChanged.connect(self._on_kind_changed)
        self.layout().itemAt(0).layout().insertWidget(1, self.kind_box)
        self._loading = False

    def _frame(self):
        return next((f for f in self.page.mainFrame().children() if f.isValid()), None)

    def _frame_js(self, script, timeout=3000):
        from PySide6.QtCore import QEventLoop, QTimer
        frame = self._frame()
        if frame is None:
            return None
        loop, box = QEventLoop(), {}

        def got(value):
            box['v'] = value
            loop.quit()
        frame.runJavaScript(script, got)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        return box.get('v')

    def _load_map(self):
        """依目前的縮放與圖層（重新）載入，座標置中。"""
        self._loading = True
        self.save_button.setEnabled(False)
        self.status.setText('等待 Google 地圖載入…')
        try:
            r = self.crop_rect()
            url = self.map_url.format(lat=self.lat, lng=self.lng, zoom=self.zoom, kind=self.kind).replace('&', '&amp;')
            self.page.setHtml(WRAPPER.format(url=url, left=r.left(), top=r.top(), width=r.width(), height=r.height()),
                              QUrl('https://localhost/'))
            if not self.wait_until(lambda: self._frame_js(MAP_READY_JS) is True):
                raise GisError('Google 地圖載入逾時，請確認網路可以連到 Google 地圖')
            self.pause(self.settle_ms)
            self.status.setText(f'{self.lat}, {self.lng}')
            self.save_button.setEnabled(True)
        finally:
            self._loading = False

    def open_map(self):
        self.show()
        self.raise_()
        self._load_map()
        self.center = {'name': '', 'lat': self.lat, 'lng': self.lng, 'source': 'google'}
        return self.center

    def _reload(self):
        if self._loading or not self.center:
            return
        for w in (self.zoom_box, self.kind_box):
            w.setEnabled(False)
        try:
            self._load_map()
        except GisError as error:
            self.status.setText(str(error))
        finally:
            for w in (self.zoom_box, self.kind_box):
                w.setEnabled(True)

    def set_zoom(self, value):
        self.zoom = int(value)
        self._reload()

    def recenter(self):
        self._reload()

    def _on_kind_changed(self, _i):
        self.kind = self.kind_box.currentData()
        self._reload()

    def grab_image(self):
        image = super().grab_image()
        if not image.isNull():
            self.center['map_type'] = self.kind
            stamp_source(image)
        return image


def stamp_source(image, text: str = '© Google'):
    """右下角來源標示。"""
    p = QPainter(image)
    font = QFont()
    font.setPixelSize(max(10, round(image.height() * 0.02)))
    p.setFont(font)
    w, h = p.fontMetrics().horizontalAdvance(text) + 8, p.fontMetrics().height() + 2
    box = QRectF(image.width() - w, image.height() - h, w, h)
    p.fillRect(box, QColor(255, 255, 255, 190))
    p.setPen(QColor('#333333'))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    p.end()


def capture_google_map(profile, lat, lng, dest, *, auto=True, parent=None, **options):
    return GoogleMapCaptureDialog(profile, lat, lng, dest, parent=parent, **options).capture(auto=auto)
