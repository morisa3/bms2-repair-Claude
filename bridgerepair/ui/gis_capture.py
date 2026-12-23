"""GIS 位置圖截圖：沿用網站登入狀態，由基本資料頁的「GIS」按鈕進入地理資訊模組，
以橋梁圖標為中心、固定比例（縮放等級）截取固定尺寸的位置圖（預設 800×600、約 100 公尺比例尺＝縮放 16）。

流程（全程唯讀，只按網站自己的 GIS 按鈕，不送出任何資料）：
1. 開啟基本資料檢視頁 /bms3/basic/inventory/view/{系統ID}/
2. 執行網站的 toGis('kmz')（表單改在同一個畫面開啟）→ /gis/KMZ/gis.asp
3. 等地圖與橋梁中心點（bms_center）載入：地圖鋪滿畫面、關閉地圖控制項、設定縮放等級並以橋梁為中心
4. 等圖磚載入完成後截圖，裁切中央 寬×高（圖標本體置中：中心點往上偏移 offset 像素）

地圖畫面比截圖範圍大一圈（margin），裁切後不會出現地圖邊角的版權字樣與控制項；
手動模式可先拖曳、縮放地圖調整範圍，紅框為截圖範圍，按「截圖儲存」。
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEventLoop, QRect, Qt, QTimer, QUrl
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout

from bridgefill.ui.browser import SitePage
from bridgefill.ui.fetcher import is_login_redirect
from PySide6.QtWebEngineWidgets import QWebEngineView

from .wheel_guard import install_wheel_guard

BASIC_VIEW = 'https://bms2.iot.gov.tw/bms3/basic/inventory/view/{id}/pre_action,/from,/'
BASIC_EDIT = 'https://bms2.iot.gov.tw/bms3/basic/inventory/edit/{id}/pre_action,/from,/'

OPEN_GIS_JS = """(() => {
  const f = document.getElementById('gis_form');
  if (!f || typeof toGis !== 'function') return false;
  f.target = '_self';
  toGis('kmz');
  return true;
})()"""

READY_JS = """(() => { try {
  return typeof google !== 'undefined' && typeof map !== 'undefined' && !!map && typeof map.getCenter === 'function'
    && typeof bms_center !== 'undefined' && bms_center.length > 0;
} catch (e) { return false; } })()"""

PREPARE_JS = """(() => {
  const c = document.getElementById('map-canvas');
  if (!c || typeof map === 'undefined' || !map) return '';
  document.documentElement.style.overflow = 'hidden';
  document.body.style.overflow = 'hidden';
  c.style.cssText = 'position:fixed !important;left:0;top:0;width:100vw;height:100vh;margin:0;z-index:2147483000';
  google.maps.event.trigger(map, 'resize');
  const p = bms_center[0];
  window.__bfCenter = new google.maps.LatLng(p[1], p[2]);
  map.setOptions({disableDefaultUI: true, zoomControl: false, mapTypeControl: false, streetViewControl: false,
                  fullscreenControl: false, rotateControl: false, scaleControl: false, keyboardShortcuts: false,
                  clickableIcons: false, gestureHandling: 'greedy'});
  window.__bfIdle = false;
  google.maps.event.addListenerOnce(map, 'idle', () => { window.__bfIdle = true; });
  map.setZoom(%(zoom)d);
  map.setCenter(window.__bfCenter);
  let box = document.getElementById('bf-crop');
  if (!box) { box = document.createElement('div'); box.id = 'bf-crop'; document.body.appendChild(box); }
  box.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483647;border:2px dashed #e00;box-sizing:border-box;'
    + 'left:%(left)dpx;top:%(top)dpx;width:%(width)dpx;height:%(height)dpx';
  return JSON.stringify({name: p[0], lat: p[1], lng: p[2]});
})()"""

RECENTER_JS = """(() => { if (!window.__bfCenter) return false; window.__bfIdle = false;
  google.maps.event.addListenerOnce(map, 'idle', () => { window.__bfIdle = true; });
  map.setZoom(%(zoom)d); map.setCenter(window.__bfCenter); return true; })()"""

ZOOM_JS = """(() => { window.__bfIdle = false; google.maps.event.addListenerOnce(map, 'idle', () => { window.__bfIdle = true; });
  map.setZoom(%(zoom)d); return true; })()"""

CROP_BOX_JS = "(() => { const b = document.getElementById('bf-crop'); if (b) b.style.display = '%s'; return true; })()"


class GisError(RuntimeError):
    pass


class GisCaptureDialog(QDialog):
    """位置圖截圖視窗。auto=True 時地圖載入完成即自動截圖、存檔並關閉。"""

    def __init__(self, profile, inventory_id, dest, *, width=800, height=600, zoom=16, offset=16, margin=(160, 120),
                 settle_ms=1500, timeout_ms=45000, title='', parent=None, urls=(BASIC_VIEW, BASIC_EDIT)):
        super().__init__(parent)
        self.urls = urls
        self.inventory_id = str(inventory_id or '').strip()
        self.dest = Path(dest)
        self.width_px, self.height_px = int(width), int(height)
        self.zoom, self.offset, self.margin = int(zoom), int(offset), margin
        self.settle_ms, self.timeout_ms = settle_ms, timeout_ms
        self.center = {}
        self.saved = None
        self.error = ''
        self.setWindowTitle(f'GIS 位置圖截圖 {title}'.strip())
        self.view = QWebEngineView(self)
        self.page = SitePage(profile, self.view, quiet=True)
        self.view.setPage(self.page)
        self.view.setFixedSize(self.width_px + margin[0], self.height_px + margin[1])
        self.status = QLabel('準備開啟 GIS…')
        self.zoom_box = QSpinBox()
        self.zoom_box.setRange(10, 20)
        self.zoom_box.setValue(self.zoom)
        self.zoom_box.setPrefix('縮放 ')
        self.zoom_box.setToolTip('Google 地圖縮放等級：16 ≈ 比例尺 100 公尺，17 ≈ 50 公尺，15 ≈ 200 公尺')
        self.zoom_box.valueChanged.connect(self.set_zoom)
        install_wheel_guard(self.zoom_box)
        recenter = QPushButton('回到橋梁中心')
        recenter.clicked.connect(self.recenter)
        self.save_button = QPushButton('截圖儲存')
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_clicked)
        close = QPushButton('關閉')
        close.clicked.connect(self.reject)
        bar = QHBoxLayout()
        bar.addWidget(self.status, 1)
        for w in (self.zoom_box, recenter, self.save_button, close):
            bar.addWidget(w)
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.view, 0, Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(f'紅框為截圖範圍（{self.width_px}×{self.height_px}）；可拖曳或縮放地圖調整後再按「截圖儲存」。')
        hint.setStyleSheet('color:#666')
        layout.addWidget(hint)

    # ------------------------------------------------------------ 等待工具（與 PageFetcher 相同作法）
    def pause(self, ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def js(self, script, timeout=8000):
        loop, box = QEventLoop(), {}

        def got(value):
            box['v'] = value
            loop.quit()
        self.page.runJavaScript(script, 0, got)
        QTimer.singleShot(timeout, loop.quit)
        loop.exec()
        return box.get('v')

    def wait_load(self, url):
        loop, box = QEventLoop(), {}

        def done(ok):
            box['ok'] = ok
            loop.quit()
        self.page.loadFinished.connect(done)
        self.view.load(QUrl(url))
        QTimer.singleShot(self.timeout_ms, loop.quit)
        loop.exec()
        try:
            self.page.loadFinished.disconnect(done)
        except RuntimeError:
            pass
        return box.get('ok', False)

    def wait_until(self, check, timeout=None, interval=300):
        waited = 0
        while waited < (timeout or self.timeout_ms):
            if not self.isVisible():
                raise GisError('截圖視窗已關閉')
            self.pause(interval)
            waited += interval
            if check():
                return True
        return False

    def crop_rect(self):
        vw, vh = self.view.width(), self.view.height()
        left = (vw - self.width_px) // 2
        top = (vh - self.height_px) // 2 - self.offset
        top = max(0, min(top, vh - self.height_px))
        return QRect(left, top, self.width_px, self.height_px)

    # ------------------------------------------------------------ 流程
    def open_map(self):
        if not self.inventory_id:
            raise GisError('沒有橋梁系統ID，無法開啟 GIS')
        self.show()
        self.raise_()
        opened = False
        for template in self.urls:
            url = template.format(id=self.inventory_id)
            self.status.setText('開啟基本資料頁…')
            if not self.wait_load(url):
                continue
            final = self.page.url().toString()
            if is_login_redirect(final, '', url):
                raise GisError('網站登入已逾時，請先在左側網站登入後再截圖')
            if self.js(OPEN_GIS_JS):
                opened = True
                break
        if not opened:
            raise GisError('基本資料頁找不到 GIS 按鈕（gis_form），請確認帳號權限或網站版面')
        self.status.setText('等待 GIS 地圖載入…')
        if not self.wait_until(lambda: '/gis/' in self.page.url().toString().lower() and bool(self.js(READY_JS, 3000))):
            raise GisError('GIS 地圖載入逾時（找不到橋梁中心點）')
        rect = self.crop_rect()
        found = self.js(PREPARE_JS % {'zoom': self.zoom, 'left': rect.left(), 'top': rect.top(),
                                      'width': rect.width(), 'height': rect.height()})
        if not found:
            raise GisError('GIS 地圖初始化失敗')
        self.center = json.loads(found)
        self.status.setText(f"{self.center.get('name', '')}（{self.center.get('lat')}, {self.center.get('lng')}）")
        self.wait_idle()
        self.save_button.setEnabled(True)
        return self.center

    def wait_idle(self):
        self.wait_until(lambda: bool(self.js('window.__bfIdle === true', 3000)), timeout=20000)
        self.pause(self.settle_ms)                      # 圖磚淡入動畫

    def set_zoom(self, value):
        self.zoom = int(value)
        if self.save_button.isEnabled():
            self.js(ZOOM_JS % {'zoom': self.zoom})

    def recenter(self):
        if self.save_button.isEnabled():
            self.js(RECENTER_JS % {'zoom': self.zoom})

    def _physical_crop(self, pixmap) -> QRect:
        ratio = pixmap.devicePixelRatio() or 1.0
        rect = self.crop_rect()
        return QRect(round(rect.left() * ratio), round(rect.top() * ratio),
                     round(rect.width() * ratio), round(rect.height() * ratio))

    def grab_image(self):
        self.js(CROP_BOX_JS % 'none')
        self.pause(250)
        try:
            for _retry in range(10):                    # 慢速電腦畫面還沒畫出來時會截到整片單色，等一下再截
                pixmap = self.view.grab()
                small = pixmap.copy(self._physical_crop(pixmap)).toImage().scaled(40, 30)
                if len({small.pixel(x, y) for x in range(40) for y in range(30)}) > 1:
                    break
                self.pause(500)
        finally:
            self.js(CROP_BOX_JS % 'block')
        image = pixmap.copy(self._physical_crop(pixmap)).toImage()
        if image.width() != self.width_px or image.height() != self.height_px:
            image = image.scaled(self.width_px, self.height_px, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return image

    def save(self):
        image = self.grab_image()
        if image.isNull():
            raise GisError('截圖失敗（畫面沒有內容）')
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(self.dest), 'PNG'):
            raise GisError(f'位置圖存檔失敗：{self.dest}')
        meta = dict(self.center, zoom=self.zoom, width=self.width_px, height=self.height_px, offset=self.offset,
                    inventory_id=self.inventory_id)
        self.dest.with_suffix('.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        self.saved = self.dest
        return self.dest

    def save_clicked(self):
        try:
            self.save()
        except GisError as error:
            QMessageBox.warning(self, 'GIS 位置圖', str(error))
            return
        self.accept()

    def capture(self, auto=True):
        """auto：自動截圖後關閉，回傳存檔路徑；手動：開啟後等使用者按「截圖儲存」。失敗時 raise GisError。"""
        try:
            self.open_map()
            if auto:
                self.save()
                self.accept()
            else:
                self.exec()
        except GisError:
            self.close()
            raise
        finally:
            self.release()
        return self.saved

    def release(self):
        try:
            self.view.setPage(None)
            self.page.deleteLater()
        except RuntimeError:
            pass


def capture_location(profile, inventory_id, dest, *, auto=True, parent=None, **options):
    return GisCaptureDialog(profile, inventory_id, dest, parent=parent, **options).capture(auto=auto)

