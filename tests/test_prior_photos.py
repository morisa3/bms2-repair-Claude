"""6.9：前期資料表附前期缺失照片（依 U 值、依分跨順序；不放位置表與檢測日期）。"""
import tempfile
import unittest
from pathlib import Path

from docx import Document

from bridgefill.core.prior_sheet import build_prior_plan, defect_view_url, photo_entries
from bridgefill.core.prior_sheet_docx import export_prior_docx, export_prior_photo_docx
from bridgefill.site.pages import parse_damage_photos

EDIT_PAGE = '''<html><head><base href="https://bms2.iot.gov.tw/bms3/"></head><body>
<table id="main"><tr><th><div class="h4">損壞照片</div><hr></th></tr><tr><td>
<div class="row"><div class="col-sm-2"><a data-fancybox="gallery" href="/bms3/upload/inspect/20261105_1_mark.jpg">
<img src="/bms3/upload/inspect/20261105_1_mark.jpg"></a></div>
<div class="col-sm-10"><a href="https://bms2.iot.gov.tw/bms3/inspect/damage_photo/edit/6839613/_popup,1/">修改</a>
<a href="https://bms2.iot.gov.tw/bms3/inspect/damage_photo/delete/6839613/_popup,1/">刪除</a> 拍攝日期：2026-11-05</div></div>
<div class="row"><div class="col-sm-2"><a data-fancybox="gallery" href="/bms3/upload/inspect/20261105_1_real_0_take.jpg">
<img src="/bms3/upload/inspect/20261105_1_real_0_take.jpg"></a></div></div>
</td></tr></table></body></html>'''


def _row(comp, cols, deru, keys=None, defects=None):
    return {'component': comp, 'columns': cols, 'deru': deru, 'status': '缺失' if defects else '良好',
            'keys': keys or {}, 'defects': defects or []}


def _defect(deru, det, remark, der, photos=()):
    return {'deru': deru, 'status': '缺失', 'deterioration': det, 'der_id': der, 'photos': list(photos),
            'fields': {'deterioration': det, 'method': '修補', 'amount': '1', 'unit': '處', 'remark': remark}}


class PhotoParseTests(unittest.TestCase):
    def test_gallery_photos_only_no_delete_or_edit(self):
        urls = parse_damage_photos(EDIT_PAGE, 'https://bms2.iot.gov.tw/bms3/inspect/damage/edit_damage/der_id,1/')
        self.assertEqual(urls, ['https://bms2.iot.gov.tw/bms3/upload/inspect/20261105_1_mark.jpg',
                                'https://bms2.iot.gov.tw/bms3/upload/inspect/20261105_1_real_0_take.jpg'])
        self.assertFalse(any('delete' in u or 'edit' in u for u in urls))

    def test_view_url(self):
        url = defect_view_url({'inspect_id': '9', 'component_form': 'girder', 'component_id': '7'}, '55')
        self.assertTrue(url.endswith('view_damage/der_id,55/inspect_id,9/component_form,girder/component_id,7/_popup,1/'))
        self.assertEqual(defect_view_url({}, '55'), '')


class PhotoPagesTests(unittest.TestCase):
    def scan(self):
        keys = {'inspect_id': '9', 'component_form': 'x', 'component_id': '1'}
        return {'header': {'橋梁名稱': '測試橋', '檢測日期': '2025-05-01', '總橋孔數': '2'}, 'rows': [
            _row('主梁', {'位置': 'S002', '編號': '2G1'}, '2 1 2 3', keys, [_defect('2 1 2 3', '裂縫', 'S2 裂縫', '30', ['u3.jpg'])]),
            _row('主梁', {'位置': 'S001', '編號': '1G1'}, '2 1 2 2', keys, [_defect('2 1 2 2', '剝落', 'S1 剝落', '10', ['u2.jpg', 'm_mark.jpg'])]),
            _row('橋台', {'位置': '橋頭', '編號': 'A001'}, '2 1 1 1', keys, [_defect('2 1 1 1', '植生', 'A1 植生', '20', ['u1.jpg'])]),
        ]}

    def test_u_filter_and_span_order(self):
        plan = build_prior_plan(self.scan(), mode='span')
        picked = [e.der_id for _t, _b, e in photo_entries(plan, {2, 3})]
        self.assertEqual(picked, ['10', '30'])                       # U=1 不附；第 1 跨在第 2 跨前
        self.assertEqual([e.der_id for _t, _b, e in photo_entries(plan, {1, 2, 3, 4})][0], '20')   # 橋頭側最前

    def test_docx_photo_pages(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            files = {}
            for name in ('u2.jpg', 'u3.jpg', 'm_mark.jpg'):
                p = Path(td) / name
                Image.new('RGB', (1600, 1200), (120, 90, 60)).save(p)
                files[name] = p
            plan = build_prior_plan(self.scan(), mode='span')
            out = export_prior_docx(plan, Path(td) / 'a.docx', photo_u={2, 3}, photo_files=files, include_mark=False)
            doc = Document(str(out))
            text = '\n'.join(p.text for p in doc.paragraphs)
            self.assertIn('前期缺失照片（U＝2、3）', text)
            self.assertNotIn('拍攝日期', text)
            self.assertEqual(len(doc.inline_shapes), 2)              # 示意圖不附：u2、u3 兩張
            heads = [[c.text for c in t.rows[0].cells] for t in doc.tables[-2:]]
            self.assertTrue(all(h[0] == '檢測項目' and 'D' in h and '損壞位置' in h and h[-1] == '損壞原因' for h in heads))
            self.assertTrue(all(t.rows[2].cells[0].text == '建議維修工法' and t.rows[2].cells[-1].text == '備註'
                                for t in doc.tables[-2:]))      # 比照網站定期檢測子表的逐筆缺失表格式
            self.assertTrue(all(t.rows[4].cells[0].text == '檢測照片' for t in doc.tables[-2:]))
            with_mark = Document(str(export_prior_docx(plan, Path(td) / 'b.docx', photo_u={2, 3}, photo_files=files)))
            self.assertEqual(len(with_mark.inline_shapes), 3)
            plain = Document(str(export_prior_docx(plan, Path(td) / 'c.docx')))
            self.assertEqual(len(plain.inline_shapes), 0)            # 沒勾附照片：版面不變

            # 6.9.002：照片另存獨立檔（文字前期資料不含照片）
            alone = Document(str(export_prior_photo_docx([plan, plan], Path(td) / 'p.docx', {2, 3}, files)))
            self.assertEqual(len(alone.inline_shapes), 6)            # 兩座各 3 張（含示意圖）
            self.assertNotIn('橋梁定期檢測前期資料表', '\n'.join(p.text for p in alone.paragraphs))
            self.assertIn('缺失照片', alone.sections[0].header.paragraphs[0].text)
            self.assertIsNone(export_prior_photo_docx(plan, Path(td) / 'none.docx', {4}, files))   # 沒有 U=4：不產生檔

    def test_v694_photos_fill_each_box_and_respect_portrait_aspect(self):
        """v6.9.004.0：照片依各格實寬等比最大化填滿格框（不再鎖死 4.2cm），直拍照片維持比例且不撐破單頁。"""
        from PIL import Image
        from bridgefill.core.prior_sheet_docx import _PHOTO_MAX_H_CM, _fit_photo_size_cm

        # 橫拍 4:3 照片應填滿格寬 95% 以上
        w1, h1 = _fit_photo_size_cm(1600, 1200, 5.83)
        w2, h2 = _fit_photo_size_cm(1600, 1200, 6.32)
        w3, h3 = _fit_photo_size_cm(1600, 1200, 4.92)
        self.assertGreater(w1, 5.5)
        self.assertGreater(w2, 6.0)
        self.assertGreater(w3, 4.6)
        self.assertAlmostEqual(w1 / h1, 1600 / 1200, places=1)

        # 直拍 9:16 照片受最大高度保護且維持原比例
        wp, hp = _fit_photo_size_cm(900, 1600, 6.32)
        self.assertAlmostEqual(hp, _PHOTO_MAX_H_CM, places=1)
        self.assertLess(wp, 3.5)

        # 實際產出 Word：同一筆缺失放 3 張橫拍照片，3 張實際寬度各對應 3 格實寬（皆顯著大於舊版 4.2cm）
        with tempfile.TemporaryDirectory() as td:
            files = {}
            for name in ('p1.jpg', 'p2.jpg', 'p3.jpg'):
                p = Path(td) / name
                Image.new('RGB', (1600, 1200), (100, 120, 140)).save(p)
                files[name] = p
            keys = {'inspect_id': '9', 'component_form': 'x', 'component_id': '1'}
            scan = {'header': {'橋梁名稱': '填滿測試橋', '檢測日期': '2025-05-01', '總橋孔數': '1'}, 'rows': [
                _row('主梁', {'位置': 'S001', '編號': '1G1'}, '2 1 2 2', keys,
                     [_defect('2 1 2 2', '剝落', 'S1 剝落', '10', ['p1.jpg', 'p2.jpg', 'p3.jpg'])]),
            ]}
            plan = build_prior_plan(scan, mode='flat')
            out = export_prior_photo_docx(plan, Path(td) / 'fill.docx', {2}, files)
            doc = Document(str(out))
            self.assertEqual(len(doc.inline_shapes), 3)
            widths_cm = [round(s.width.cm, 2) for s in doc.inline_shapes]
            self.assertGreater(widths_cm[0], 5.5)
            self.assertGreater(widths_cm[1], 6.0)
            self.assertGreater(widths_cm[2], 4.6)


if __name__ == '__main__':
    unittest.main()
