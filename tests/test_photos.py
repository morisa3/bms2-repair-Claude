"""橋梁照片簿：六格名稱、可選日期、拖入與交換、照片簿列表讀取，以及在本機模擬網站上實際上傳與防重傳。"""
import os
import re
import sys
import tempfile
import threading
import unittest
from datetime import date
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from bridgefill.core.bridge_photos import (LAND, WATER, PhotoPlan, add_photo_url, date_choices, exif_date,
                                           parse_photo_list, slot_names)
from bridgefill.site.pages import parse_basic_data

JPEG = b'\xff\xd8\xff\xe1\x00\x20Exif\x00\x00MM2026:11:03 09:12:30\x00\xff\xd9'


class CoreTests(unittest.TestCase):
    def test_slot_names_follow_river_cross(self):
        self.assertEqual(slot_names('是'), WATER)
        self.assertEqual(slot_names('否'), LAND)
        self.assertEqual(slot_names(''), WATER)
        self.assertEqual(LAND, ('橋頭近端', '橋尾遠端', '右側側照', '左側側照', '往外右側', '往外左側'))

    def test_yunlin_version(self):
        from bridgefill.core.bridge_photos import YUNLIN, bridge_kind
        self.assertEqual(YUNLIN, ('橋頭近端', '橋尾遠端', '橋左側照', '橋右側照', '往外上游', '往外下游'))
        self.assertEqual(bridge_kind('否', '雲林縣政府'), '雲林縣陸橋')        # 2026-11-27：雲林縣陸橋改用往外右側／往外左側
        self.assertEqual(slot_names('是', '南投縣政府'), WATER)
        plan = PhotoPlan.create('是', agency='雲林縣政府')
        self.assertEqual(([s.title for s in plan.slots], plan.kind), (list(YUNLIN), '雲林縣'))
        water = PhotoPlan.create('是')
        water.slots[0].path, water.slots[2].path = 'a.jpg', 'c.jpg'
        moved = PhotoPlan.create('是', water, kind='雲林縣')                   # 同名沿用、不同名依位置沿用
        self.assertEqual((moved.slots[0].path, moved.slots[4].path), ('a.jpg', 'c.jpg'))
        self.assertEqual(PhotoPlan.from_dict(moved.to_dict()).kind, '雲林縣')

    def test_river_cross_from_basic_page(self):
        select = '<select id="river_cross" name="river_cross"><option value=""></option><option selected>否</option><option>是</option></select>'
        self.assertEqual(parse_basic_data(f'<html><body>{select}</body></html>').values['river_cross'], '否')
        hidden = '<input name="river_cross" type="hidden" value="是"> 是'
        self.assertEqual(parse_basic_data(f'<html><body>{hidden}</body></html>').values['river_cross'], '是')

    def test_date_choices(self):
        choices = date_choices('2026-11-04', ['2026:11:03'], today=date(2026, 11, 17), around=1)
        self.assertEqual(choices, ['2026-11-03', '2026-11-04', '2026-11-05', '2026-11-17'])

    def test_exif_date_and_place_swap(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / 'a.jpg'
            photo.write_bytes(JPEG)
            other = Path(folder) / 'b.png'
            other.write_bytes(b'png')
            self.assertEqual(exif_date(photo), '2026-11-03')
            plan = PhotoPlan.create('否')
            rest = plan.place([photo, other, Path(folder) / 'note.txt'], '2026-11-04')
            self.assertEqual(rest, [])
            self.assertEqual([s.path for s in plan.slots[:2]], [str(photo), str(other)])
            self.assertEqual(plan.slots[0].date, '2026-11-03')        # EXIF
            self.assertEqual(plan.slots[1].date, '2026-11-04')        # 沒有 EXIF：檢測日期
            plan.swap(0, 3)
            self.assertEqual((plan.slots[0].path, plan.slots[3].path), ('', str(photo)))
            plan.place([other], '2026-11-04', start=3)                # 單張拖到有照片的格子：取代
            self.assertEqual(plan.slots[3].path, str(other))
            # 切換成跨水橋：依位置沿用照片
            water = PhotoPlan.create('是', plan)
            self.assertEqual([s.title for s in water.slots], list(WATER))
            self.assertEqual(water.slots[3].path, str(other))
            self.assertEqual(PhotoPlan.from_dict(water.to_dict()).slots[3].path, str(other))

    def test_parse_list_and_add_url(self):
        page = Site.list_page([{'date': '2026-11-04', 'title': '往外右側', 'note': ''}])
        self.assertEqual([{k: p[k] for k in ('date', 'title', 'note')} for p in parse_photo_list(page)],
                         [{'date': '2026-11-04', 'title': '往外右側', 'note': ''}])
        self.assertEqual(add_photo_url(page),
                         'https://bms2.iot.gov.tw/bms3/basic/inventory_photo/add/inventory_id,8/_popup,1/_close,2/')

    def test_real_photo_book(self):
        path = Path(__file__).resolve().parents[1] / 'fixtures' / 'private' / 'pages' / '產業一號橋-照片簿.html'
        if not path.exists():
            self.skipTest('沒有實際網頁')
        from bridgefill.core.bridge_photos import current_page, same_period
        page = path.read_text(encoding='utf-8')
        photos = parse_photo_list(page)
        self.assertEqual(len(photos), 20)                        # 第 1 頁 20 張（新到舊，含往年）
        self.assertEqual({k: photos[0][k] for k in ('date', 'title', 'note', 'id')},
                         {'date': '2026-11-03', 'title': '橋頭近端', 'note': '', 'id': '1432074'})   # 含修改頁連結的照片 ID
        self.assertEqual(current_page(page), 1)
        self.assertTrue(add_photo_url(page).endswith('/inventory_photo/add/inventory_id,31858/_popup,1/_close,2/'))
        self.assertTrue(same_period(photos, '橋頭近端', '2026-11-20'))    # 本期已上傳過
        self.assertFalse(same_period(photos, '橋頭近端', '2027-11-20'))   # 往年的不算


class Site(BaseHTTPRequestHandler):
    photos, posts, save, page, real_add, reply, requests = [], [], True, 1, '', '', []

    @staticmethod
    def list_page(photos):
        rows = ''.join(f'<tr><td><img src="x.jpg"></td><td>{p["date"]}</td><td>{p["title"]}</td><td>{p["note"]}</td>'
                       f'<td><a href="/bms3/basic/inventory_photo/edit/{p.get("id", 1)}/_popup,1/_close,2/">修改</a>'
                       f'<input type="button" value="刪除" onclick="location=\'/bms3/basic/inventory_photo/delete/1/\'"></td></tr>'
                       for p in photos)
        # 比照實際網頁（2026-11-17 產業一號橋照片簿）：新增圖片以 easy_popup 開彈出頁、表頭在 thead 用 td、有分頁
        return f"""<html><body><input type="button" value="返回橋梁基本資料" onclick="location='/bms3/basic/inventory/edit/8/'">
<input type="button" name="button1" value="新增圖片" onclick="easy_popup('/bms3/basic/inventory_photo/add/inventory_id,8/_popup,1/_close,2/','1030,600');">
<table><tr><td><table id="main"><thead><tr><td>照片</td><td>拍照日期</td><td>照片標題</td><td>照片說明</td><td>&nbsp;</td></tr></thead>
<tbody>{rows}</tbody></table></td></tr></table>
<ul class="pagination"><li class="page-item active"><span class="current page-link">{Site.page}</span></li>
<li><a onclick="return setPage('2');">2</a></li></ul></body></html>"""

    def do_GET(self):
        Site.requests.append(self.path)
        if '/inventory_photo/list/' in self.path:
            body = self.list_page(Site.photos)
        elif '/inventory_photo/edit/' in self.path:            # 比照實際「修改照片頁」（2026-11-26 使用者提供）
            ident = re.search(r'/edit/(\d+)/', self.path)[1]
            photo = next(p for p in Site.photos if str(p.get('id')) == ident)
            body = f"""<html><body><form name="form1" id="form1" method="post" enctype="multipart/form-data"
action="/bms3/basic/inventory_photo/update/_popup,1/" onsubmit="return true;">
<input type="hidden" name="id" value="{ident}"><input type="hidden" name="inventory_id" value="8">
<input type="text" name="date" id="date" value="{photo['date']}"><input type="text" name="name" id="name" value="{photo['title']}" maxlength="100">
<textarea name="text" id="text">{photo['note']}</textarea>
<input type="button" value="返回列表" onclick="xajax_redirect_last('list');"><input type="submit" value="確定送出">
<input type="hidden" name="_close" value="2"></form></body></html>"""
        elif '/inventory_photo/add/' in self.path and Site.real_add:
            body = Site.real_add
        elif '/inventory_photo/add/' in self.path:
            row = lambda n: f"""<tr class="add_tr"><td><input type="file" class="file" name="file[]" id="file{n}" require="true"></td>
<td><img class="file_img"></td><td><input name="date[]" type="text" class="date" id="date{n}" onclick="calendar(this);" value="" size="10"></td>
<td><input name="name[]" id="name" type="text" value="" maxlength="100" require="true"></td>
<td><textarea name="text[]" rows="3" id="text"></textarea></td>
<td><input type="button" name="button1" value="刪除" onclick="location='/bms3/basic/inventory_photo/delete/9/'"></td></tr>"""
            # 比照實際的新增照片視窗：預設 3 列、每列檔案必填（空列會讓網站檢查不通過）
            body = f"""<html><body><form name="form1" id="form1" method="post" class="uk-form" enctype="multipart/form-data"
action="/bms3/basic/inventory_photo/insert/_popup,1/" onsubmit="return Array.from(this.querySelectorAll('input[type=file]')).every(f => f.files.length) && confirm('確定新增？');">
<input name="inventory_id" type="hidden" value="8"><table><tr><td><input type="button" name="button1" value="新增圖片" onclick="addRow(8);"></td></tr>
<tr><td><table class="simple"><tbody><tr><th>上傳照片</th><th>照片預覽</th><th>拍照日期</th><th><b class="ns">*</b>照片標題</th><th>照片說明</th><th>&nbsp;</th></tr></tbody>
<tbody>{row('')}{row(2)}{row(3)}</tbody></table></td></tr></table>
<div style="text-align:center;"><div>單一檔案限制10MB以下</div><br><input type="submit" name="button1" value="確定送出" class="button green"></div>
<input type="hidden" value="2" name="_close"></form></body></html>"""
        else:
            body = 'not found'
        self.send_response(200 if body != 'not found' else 404)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(body.encode('utf-8'))

    def do_POST(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        message = BytesParser(policy=default).parsebytes(
            f'Content-Type: {self.headers["Content-Type"]}\r\n\r\n'.encode() + data)
        fields = {}
        for part in message.iter_parts():
            name = part.get_param('name', header='content-disposition')
            payload = part.get_payload(decode=True) or b''
            fields.setdefault(name, []).append((part.get_filename(), payload) if part.get_filename() is not None
                                               else payload.decode('utf-8'))
        fields = {k: v[0] if len(v) == 1 else v for k, v in fields.items()}
        Site.posts.append((self.path, fields))
        if '/inventory_photo/update/' in self.path:
            if Site.save:
                photo = next(p for p in Site.photos if str(p.get('id')) == fields['id'])
                photo.update(title=fields['name'], date=fields['date'], note=fields['text'])
        elif Site.save:
            Site.photos.append({'date': fields.get('date[]', ''), 'title': fields.get('name[]', ''),
                                'note': fields.get('text[]', '')})
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write((Site.reply or '<script>alert("新增完成")</script>').encode('utf-8'))

    def log_message(self, *args):
        pass


LIST_URL = 'https://bms2.iot.gov.tw/bms3/basic/inventory_photo/list/inventory_id,8/'


class UploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        if sys.platform.startswith('linux') and hasattr(os, 'geteuid') and os.geteuid() == 0:
            os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox')
        try:
            from PySide6.QtWidgets import QApplication
            from bridgefill.ui.browser import make_profile
            from bridgefill.ui.filler import SiteFiller
        except ImportError as error:
            raise unittest.SkipTest(f'QtWebEngine 無法載入：{error}')
        cls.app = QApplication.instance() or QApplication([])
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.profile = make_profile(Path(cls.folder.name) / 'profile')
        cls.filler = SiteFiller(cls.profile, delay_ms=0, timeout_ms=8000,
                                rewrite=lambda url: url.replace('https://bms2.iot.gov.tw', cls.base))
        cls.photo = Path(cls.folder.name) / '橋頭.jpg'
        cls.photo.write_bytes(JPEG)

    @classmethod
    def tearDownClass(cls):
        cls.filler.release()
        cls.server.shutdown()

    def setUp(self):
        from bridgefill.core.fill import FillLog
        Site.photos, Site.posts, Site.save, Site.page, Site.real_add, Site.reply = [], [], True, 1, '', ''
        self.filler.start_photo_batch()
        self.log = FillLog(Path(self.folder.name) / f'{self._testMethodName}.json')
        self.plan = PhotoPlan.create('否')
        self.plan.place([self.photo], '2026-11-04')
        self.plan.slots[0].note = '說明文字'

    def test_site_reload_after_upload_does_not_resubmit(self):
        """實測問題：送出後網站回應頁的腳本重新整理（重新整理＝再送出一次），曾造成無限重複上傳。"""
        from bridgefill.ui.filler import FillError
        Site.reply = ('<script>alert("新增完成"); location.reload();'
                      'setTimeout(function () { location.reload(); }, 300);</script>')
        slot = self.plan.slots[0]
        self.assertEqual(self.filler.upload_photo(LIST_URL, slot, self.log), '已上傳')
        self.filler.pause(1500)                                   # 等網站腳本可能的重新整理
        self.assertEqual(len(Site.posts), 1)
        self.assertIn('自動重新整理', self.log.get('照片:橋頭近端')['message'])
        # 一批最多六次送出
        self.filler.photo_posts = 6
        other = self.plan.slots[1]
        other.path, other.date = str(self.photo), '2026-11-05'
        with self.assertRaisesRegex(FillError, '上限 6 張'):
            self.filler.upload_photo(LIST_URL, other, self.log)
        self.assertEqual(len(Site.posts), 1)

    def test_upload_and_verify(self):
        from bridgefill.core.fill import DONE
        slot = self.plan.slots[0]
        self.assertEqual(self.filler.upload_photo(LIST_URL, slot, self.log), '已上傳')
        self.assertEqual(len(Site.posts), 1)
        path, fields = Site.posts[0]
        self.assertIn('/inventory_photo/insert/', path)
        self.assertEqual((fields['name[]'], fields['date[]'], fields['text[]']), ('橋頭近端', '2026-11-03', '說明文字'))
        self.assertEqual(fields['file[]'], ('橋頭.jpg', JPEG))                    # 只送一列（其餘空列已移除）
        self.assertEqual((fields['inventory_id'], fields['_close']), ('8', '2'))
        self.assertEqual(self.log.get('照片:橋頭近端')['status'], DONE)
        self.assertFalse(any('delete' in u or 'edit' in u for u in self.filler.page.submitted))
        # 再上傳一次：照片簿已有，不重傳
        self.assertEqual(self.filler.upload_photo(LIST_URL, slot, self.log), '網站已有')
        self.assertEqual(len(Site.posts), 1)

    def test_rename_photo_title(self):
        """修正照片標題（2026-11-26）：只送出標題，日期、說明不變；回讀核對；不開刪除頁；照片簿已是新標題不重送。"""
        from bridgefill.core.bridge_photos import rename_plan
        from bridgefill.core.fill import DONE
        from bridgefill.ui.filler import FillError
        Site.photos = [{'id': n, 'date': '2026-11-03', 'title': t, 'note': '說明'} for n, t in
                       enumerate(('橋頭近端', '橋尾遠端', '往外上游', '往外下游', '上游側照', '下游側照'), 1)]
        plan = rename_plan(parse_photo_list(Site.list_page(Site.photos)), 2026, '雲林縣')
        self.assertEqual([(i['old'], i['new']) for i in plan], [('上游側照', '橋左側照'), ('下游側照', '橋右側照')])
        self.assertEqual(self.filler.rename_photo(LIST_URL, plan[0], self.log), '已修改')
        path, fields = Site.posts[-1]
        self.assertIn('/inventory_photo/update/', path)
        self.assertEqual((fields['id'], fields['name'], fields['date'], fields['text']), ('5', '橋左側照', '2026-11-03', '說明'))
        self.assertEqual(Site.photos[4]['title'], '橋左側照')
        self.assertEqual(self.log.get('照片標題:5')['status'], DONE)
        self.assertFalse(any('delete' in r for r in Site.requests))
        self.assertEqual(self.filler.rename_photo(LIST_URL, plan[0], self.log), '已是新標題')      # 不重送
        self.assertEqual(len(Site.posts), 1)
        changed = dict(plan[1], old='別的標題')                                             # 照片簿和確認時不同：不送出
        with self.assertRaisesRegex(FillError, '和確認時不同'):
            self.filler.rename_photo(LIST_URL, changed, self.log)
        Site.save = False                                                                   # 網站沒有改到：待確認
        with self.assertRaisesRegex(FillError, '待確認'):
            self.filler.rename_photo(LIST_URL, plan[1], self.log)
        with self.assertRaisesRegex(FillError, '不會自動重送'):
            self.filler.rename_photo(LIST_URL, plan[1], self.log)
        self.assertEqual(len(Site.posts), 2)

    def test_real_edit_page(self):
        """使用者存下的實際「修改照片頁」：解析出照片 ID、橋梁系統ID、日期、標題與唯一的「確定送出」。"""
        from bridgefill.core.bridge_photos import parse_photo_edit
        path = Path(__file__).resolve().parents[1] / 'fixtures' / 'private' / 'pages' / '產業一號橋-修改照片頁.html'
        if not path.exists():
            self.skipTest('沒有實際網頁')
        form = parse_photo_edit(path.read_text(encoding='utf-8', errors='replace'))
        self.assertEqual({k: form[k] for k in ('id', 'inventory_id', 'date', 'name')},
                         {'id': '1438276', 'inventory_id': '22784', 'date': '2026-11-24', 'name': '橋頭近端'})
        self.assertIn('/inventory_photo/update/', form['action'])

    def test_real_add_window(self):
        """使用者存下的實際「新增照片視窗」（3 列、網站腳本不在）：只送出 1 列，欄位名稱正確（送到本機模擬網站）。"""
        path = Path(__file__).resolve().parents[1] / 'fixtures' / 'private' / 'pages' / '產業一號橋-新增照片視窗.html'
        if not path.exists():
            self.skipTest('沒有實際網頁')
        Site.real_add = path.read_text(encoding='utf-8').replace('https://bms2.iot.gov.tw', '')
        from bridgefill.ui.filler import FillError
        with self.assertRaisesRegex(FillError, '橋梁系統ID'):                      # 表單是別座橋：不送出
            self.filler.upload_photo(LIST_URL, self.plan.slots[0], self.log)
        self.assertEqual(Site.posts, [])
        url = LIST_URL.replace('inventory_id,8', 'inventory_id,31858')
        self.assertEqual(self.filler.upload_photo(url, self.plan.slots[0], self.log), '已上傳')
        path, fields = Site.posts[0]
        self.assertEqual(path, '/bms3/basic/inventory_photo/insert/_popup,1/')
        self.assertEqual((fields['name[]'], fields['date[]'], fields['file[]']), ('橋頭近端', '2026-11-03', ('橋頭.jpg', JPEG)))
        self.assertEqual((fields['inventory_id'], fields['_close']), ('31858', '2'))

    def test_batch_reuses_photo_list(self):
        """同一批連續上傳：第二張沿用第一張上傳後讀到的照片簿，不再重開一次；背景頁面不下載圖片。"""
        from PySide6.QtWebEngineCore import QWebEngineSettings
        self.assertFalse(self.filler.page.settings().testAttribute(QWebEngineSettings.WebAttribute.AutoLoadImages))
        second = self.plan.slots[1]
        second.path, second.date = str(self.photo), '2026-11-04'
        before = len(Site.requests)
        self.filler.upload_photo(LIST_URL, self.plan.slots[0], self.log)
        first = [p for p in Site.requests[before:] if '/inventory_photo/list/' in p]
        self.filler.upload_photo(LIST_URL, second, self.log)
        both = [p for p in Site.requests[before:] if '/inventory_photo/list/' in p]
        self.assertEqual((len(first), len(both)), (2, 3))        # 第二張只在上傳後讀一次
        self.assertEqual(len(Site.posts), 2)

    def test_unclear_result_is_never_reuploaded(self):
        from bridgefill.core.fill import PENDING
        from bridgefill.ui.filler import FillError
        Site.save = False
        slot = self.plan.slots[0]
        with self.assertRaisesRegex(FillError, '沒有出現'):
            self.filler.upload_photo(LIST_URL, slot, self.log)
        self.assertEqual(self.log.get('照片:橋頭近端')['status'], PENDING)
        with self.assertRaisesRegex(FillError, '不會自動重傳'):
            self.filler.upload_photo(LIST_URL, slot, self.log)
        self.assertEqual(len(Site.posts), 1)

    def test_same_title_other_date(self):
        from bridgefill.ui.filler import FillError
        # 往年同標題的照片：照常上傳
        Site.photos = [{'date': '2025-12-04', 'title': '橋頭近端', 'note': ''}]
        self.assertEqual(self.filler.upload_photo(LIST_URL, self.plan.slots[0], self.log), '已上傳')
        # 本期附近已有同標題（日期不同）：停止，不重複上傳也不刪除
        Site.photos, Site.posts = [{'date': '2026-11-04', 'title': '橋尾遠端', 'note': ''}], []
        self.filler.start_photo_batch()               # 新的一批：重新讀照片簿（同一批內沿用上一張讀到的）
        slot = self.plan.slots[1]
        slot.path, slot.date = str(self.photo), '2026-11-05'
        with self.assertRaisesRegex(FillError, '本期已上傳過'):
            self.filler.upload_photo(LIST_URL, slot, self.log)
        self.assertEqual(Site.posts, [])

    def test_not_first_page_stops(self):
        from bridgefill.ui.filler import FillError
        Site.page = 2
        with self.assertRaisesRegex(FillError, '第 1 頁'):
            self.filler.upload_photo(LIST_URL, self.plan.slots[0], self.log)
        self.assertEqual(Site.posts, [])


class PullCurrentPhotosTests(unittest.TestCase):
    """5.3.000.0：回讀本期照片暫存預覽、異名括號顯示、拖曳調整與修正標題後自動清除暫存。"""

    def test_parse_image_url_and_match_and_swap_and_cleanup(self):
        from bridgefill.core.bridge_photos import (
            match_year_photos_to_slots, rename_plan_from_slots,
        )
        from bridgefill.ui.fetcher import is_read_only_image_url

        self.assertTrue(is_read_only_image_url('https://bms2.iot.gov.tw/bms3/uploads/photo/123.jpg'))
        self.assertFalse(is_read_only_image_url('https://bms2.iot.gov.tw/bms3/basic/inventory_photo/delete/1/'))
        self.assertFalse(is_read_only_image_url('https://evil.example.com/a.jpg'))

        html_page = (
            '<html><head><base href="https://bms2.iot.gov.tw/bms3/"></head><body>'
            '<table><tr><th>照片</th><th>拍照日期</th><th>照片標題</th><th>照片說明</th><th></th></tr>'
            '<tr><td><img src="uploads/p1.jpg"></td><td>2026-11-03</td><td>橋頭近照</td><td>註1</td>'
            '<td><a href="/bms3/basic/inventory_photo/edit/101/">修改</a></td></tr>'
            '<tr><td><img src="/bms3/uploads/p2.jpg"></td><td>2026-11-03</td><td>上游側照</td><td></td>'
            '<td><a href="/bms3/basic/inventory_photo/edit/102/">修改</a></td></tr>'
            '<tr><td><img src="/bms3/uploads/p3.jpg"></td><td>2026-11-03</td><td>橋右側照</td><td></td>'
            '<td><a href="/bms3/basic/inventory_photo/edit/103/">修改</a></td></tr>'
            '</table></body></html>'
        )
        photos = parse_photo_list(html_page)
        self.assertEqual(photos[0]['image_url'], 'https://bms2.iot.gov.tw/bms3/uploads/p1.jpg')
        self.assertEqual(photos[1]['image_url'], 'https://bms2.iot.gov.tw/bms3/uploads/p2.jpg')

        plan = PhotoPlan.create('是', agency='雲林縣政府')  # 橋頭近端, 橋尾遠端, 橋左側照, 橋右側照, 往外上游, 往外下游
        matches = dict(match_year_photos_to_slots(plan, photos, 2026))
        self.assertEqual(matches[0]['title'], '橋頭近照')  # 橋頭近照 → 對應 橋頭近端
        self.assertEqual(matches[3]['title'], '橋右側照')  # 精準同標題 → 橋右側照
        self.assertIn('上游側照', {p['title'] for p in matches.values()})

        # 套用回讀暫存預覽並驗證 to_dict 不寫入暫存路徑、ready 為 False、swap 保留預覽資訊
        for idx, photo in matches.items():
            s = plan.slots[idx]
            s.path = f'/tmp/preview_{idx}.jpg'
            s.date = photo['date']
            s.remote_title = photo['title']
            s.remote_id = photo['id']
            s.is_remote_preview = True
            s.status = f"網站已有（照片簿 {photo['date']}）"
        self.assertFalse(plan.slots[0].ready)
        saved = plan.to_dict()
        self.assertEqual(saved['slots'][0]['path'], '')

        # 把「上游側照」拖曳換到「往外上游」（第 4 格），再產生修正計畫應直接對準「往外上游」
        up_idx = next(i for i, s in enumerate(plan.slots) if s.remote_title == '上游側照')
        plan.swap(up_idx, 4)
        self.assertEqual(plan.slots[4].remote_title, '上游側照')
        self.assertTrue(plan.slots[4].is_remote_preview)
        rplan = rename_plan_from_slots(plan, photos, 2026, '雲林縣')
        by_old = {item['old']: item['new'] for item in rplan}
        self.assertEqual(by_old['橋頭近照'], '橋頭近端')
        self.assertEqual(by_old['上游側照'], '往外上游')
        self.assertNotIn('橋右側照', by_old)  # 標題已相符不需改

    def test_slot_widget_shows_mismatched_title_in_parentheses_and_cleans_temp_on_rename(self):
        from types import SimpleNamespace
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication, QWidget
        from bridgefill.ui.photo_panel import PhotoPanel
        from bridgefill.ui.photo_export_mixin import PhotoExportMixin

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample_png = root / 'sample.png'
            img = QImage(8, 8, QImage.Format.Format_RGB32)
            img.fill(0x336699)
            self.assertTrue(img.save(str(sample_png), 'PNG'))
            png_bytes = sample_png.read_bytes()

            class FakeFetcher:
                delay_ms = 0
                rewrite = staticmethod(lambda u: u)

                def download_file(self, url, dest):
                    Path(dest).parent.mkdir(parents=True, exist_ok=True)
                    Path(dest).write_bytes(png_bytes)
                    return Path(dest)

            class FakeFiller:
                def __init__(self):
                    self.renamed = []

                def rename_photo(self, url, item, log):
                    self.renamed.append((item['old'], item['new']))
                    return '已修正'

            class DummyHost(QWidget, PhotoExportMixin):
                def __init__(self):
                    super().__init__()
                    self.busy = False
                    self.temp_dir = root / 'temp'
                    self.review_dir = root / 'review'
                    self.review_dir.mkdir(parents=True, exist_ok=True)
                    self.photo_panel = PhotoPanel()
                    self.photo_bridge = {'name': '莿桐N6', 'date': '2026-11-29', 'inventory': '22454', 'agency': '雲林縣政府', 'river_cross': '是'}
                    self.photo_panel.set_context('是', '2026-11-29', None, '雲林縣政府')
                    self.fetcher = FakeFetcher()
                    self.filler = FakeFiller()
                    self.logs = []
                    self._status = SimpleNamespace(showMessage=lambda *a, **k: None)

                def statusBar(self):
                    return self._status

                def set_busy(self, on):
                    self.busy = on

                def log(self, msg):
                    self.logs.append(msg)

                def this_year(self):
                    return '2026'

                def check_photo_book(self, force=False):
                    pass

            host = DummyHost()
            photos = [
                {'id': '101', 'date': '2026-11-03', 'title': '橋頭近照', 'note': '',
                 'edit_url': 'https://bms2.iot.gov.tw/bms3/basic/inventory_photo/edit/101/',
                 'image_url': 'https://bms2.iot.gov.tw/bms3/uploads/p1.png'},
                {'id': '102', 'date': '2026-11-03', 'title': '橋右側照', 'note': '',
                 'edit_url': 'https://bms2.iot.gov.tw/bms3/basic/inventory_photo/edit/102/',
                 'image_url': 'https://bms2.iot.gov.tw/bms3/uploads/p2.png'},
            ]
            host.photo_panel.set_book(photos, '2026')
            self.assertTrue(host.photo_panel.pull_button.isEnabled())
            self.assertIn('2 張', host.photo_panel.pull_button.text())

            loaded = host.pull_current_photos(ask=False)
            self.assertEqual(loaded, 2)
            preview_dir = host._photo_preview_dir
            self.assertIsNotNone(preview_dir)
            self.assertTrue(preview_dir.is_dir())
            self.assertEqual(len(list(preview_dir.glob('*.png'))), 2)

            # 標題不同（橋頭近端 vs 網站 橋頭近照）：上方標題旁應括號顯示
            self.assertIn('橋頭近端', host.photo_panel.slots[0].title.text())
            self.assertIn('（橋頭近照）', host.photo_panel.slots[0].title.text())
            # 標題相同（橋右側照）：不應重複顯示括號
            self.assertEqual(host.photo_panel.slots[3].title.text(), '橋右側照')

            # 執行修正照片標題 → 應自動清除暫存資料夾與預覽格
            res = host.rename_photo_titles(chosen=[{
                'id': '101',
                'edit_url': 'https://bms2.iot.gov.tw/bms3/basic/inventory_photo/edit/101/',
                'date': '2026-11-03',
                'old': '橋頭近照',
                'new': '橋頭近端',
            }])
            self.assertEqual(res['橋頭近照'], '已修正')
            self.assertFalse(preview_dir.exists())
            self.assertIsNone(host._photo_preview_dir)
            self.assertFalse(any(s.is_remote_preview for s in host.photo_panel.plan.slots))
            self.assertEqual(host.photo_panel.slots[0].title.text(), '橋頭近端')


if __name__ == '__main__':
    unittest.main()
