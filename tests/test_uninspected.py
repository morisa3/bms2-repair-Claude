"""前期漏檢列（主頁該列沒有狀態、DERU 空白、「詳細資料」沒有筆數）：不算讀取失敗；
總表前期觀測劣化 U=2 寫「A2引道路堤護欄未有檢測紀錄(114年)」紅色粗體（四湖N16 前期 2025-06-09）。"""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText

from bridgefill.core import bridge_list as bl
from bridgefill.site.pages import ComponentRow
from bridgefill.site.scan import is_uninspected, validate_prior_scan


def row(deru, count):
    return ComponentRow('引道路堤護欄', 'approach_guard', {'引道路堤護欄位置': '橋尾', '護欄型式': '實心式'}, deru,
                        '', count, 'https://bms2.iot.gov.tw/x', {})


class UninspectedTests(unittest.TestCase):
    def test_detect_row(self):
        self.assertTrue(is_uninspected(row('', None)))
        self.assertTrue(is_uninspected(row('_ _ _ _', None)))
        self.assertFalse(is_uninspected(row('2 1 2 2', 2)))
        self.assertFalse(is_uninspected(row('', 1)))          # 有筆數：照常讀取

    def scan(self):
        return {'header': {'橋梁名稱': '四湖N16', '檢測日期': '2025-06-09'}, 'rows': [
            {'component': '引道路堤護欄', 'label': '引道路堤護欄位置：橋頭', 'columns': {'引道路堤護欄位置': '橋頭'},
             'keys': {'inventory_id': '22489'}, 'ok': True, 'check': '', 'defects': []},
            {'component': '引道路堤護欄', 'label': '引道路堤護欄位置：橋尾', 'columns': {'引道路堤護欄位置': '橋尾'},
             'keys': {'inventory_id': '22489'}, 'ok': True, 'check': '未有檢測紀錄（漏檢），未開啟', 'defects': [],
             'uninspected': True}]}

    def test_validate_and_lines(self):
        self.assertEqual(validate_prior_scan(self.scan(), '22489'), (True, ''))
        self.assertEqual(bl.uninspected_lines(self.scan(), 114), ['A2引道路堤護欄未有檢測紀錄(114年)'])
        self.assertEqual(bl.with_uninspected('無', ['A2引道路堤護欄未有檢測紀錄(114年)']), '1.A2引道路堤護欄未有檢測紀錄(114年)')
        self.assertEqual(bl.with_uninspected('1.A1伸縮縫滲水(114年)', ['X']), '1.A1伸縮縫滲水(114年)\n2.X')

    def test_written_red_bold(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '總表.xlsx'
            wb = Workbook()
            sheet = wb.active
            sheet.title = '四湖'
            sheet.append(['序號', '二代系統ID', '橋梁名稱', '前期觀測劣化\n(U=2)', '系統填寫完成'])
            sheet.append([1, 22489, '四湖N16', None, None])
            wb.save(path)
            sources = bl.Sources('22489', {'橋梁名稱': '四湖N16'}, {}, [], None)
            sources.uninspected = bl.uninspected_lines(self.scan(), 114)
            book = bl.open_book(path)
            bl.write_row(book, sources, '四湖')
            bl.save_book(book, path)
            cell = load_workbook(path, rich_text=True)['四湖']['D2']
            self.assertIsInstance(cell.value, CellRichText)
            self.assertEqual(str(cell.value), '1.A2引道路堤護欄未有檢測紀錄(114年)')
            block = cell.value[0]
            self.assertTrue(block.font.b)
            self.assertEqual(str(block.font.color.rgb), 'FFFF0000')
            self.assertEqual(bl.generated_state(cell), 'same')              # 程式產生、未人工修改
            again = bl.open_book(path)                                     # 再同步：維持紅字，不當成人工修改
            bl.write_row(again, sources, '四湖')
            self.assertIsInstance(again['四湖']['D2'].value, CellRichText)


if __name__ == '__main__':
    unittest.main()


class ViewOnlyListTests(unittest.TestCase):
    """前期第一級列表只有「檢視」按鈕、第一筆是 D=1 的良好紀錄（四湖N16 前期 2025-06-09 引道路堤護欄橋頭）。"""

    HTML = '''<html><body><table class="simple"><tbody>
    <tr><td><div><span class="der_h">D:</span><span class="der_v">1</span>
      <span class="der_h">E:</span><span class="der_v"></span><span class="der_h">R:</span><span class="der_v"></span>
      <span class="der_h">U:</span><span class="der_v"></span><span class="der_h">劣化類型：</span><span class="der_i"></span></div>
      <div><span class="der_h">建議維修工法ID：</span><span class="der_v"></span></div></td>
      <td><a href="/bms3/inspect/damage/view_damage/der_id,111/inspect_id,9/component_form,approach_guard/component_id,1/_popup,1/">檢視</a></td></tr>
    <tr><td><div><span class="der_h">D:</span><span class="der_v">2</span>
      <span class="der_h">E:</span><span class="der_v">1</span><span class="der_h">R:</span><span class="der_v">2</span>
      <span class="der_h">U:</span><span class="der_v">2</span><span class="der_h">劣化類型：</span><span class="der_i">混凝土剝落、破碎、鋼筋外露、銹蝕</span></div>
      <div><span class="der_h">建議維修工法ID：</span><span class="der_v">1892199</span></div></td>
      <td><a href="/bms3/inspect/damage/view_damage/der_id,222/inspect_id,9/component_form,approach_guard/component_id,1/_popup,1/">檢視</a></td></tr>
    </tbody></table></body></html>'''

    def test_both_entries_read(self):
        from bridgefill.site.pages import DEFECT, GOOD, check_count, parse_defect_list
        found = parse_defect_list(self.HTML)
        self.assertEqual([(d.deru, d.status, d.der_id, d.method_id) for d in found],
                         [('1___', GOOD, '111', ''), ('2122', DEFECT, '222', '1892199')])
        self.assertTrue(all(d.view_url and not d.edit_url for d in found))
        main = ComponentRow('引道路堤護欄', 'approach_guard', {'引道路堤護欄位置': '橋頭'}, '2 1 2 2', DEFECT, 2, '', {})
        self.assertTrue(check_count(main, found).ok)                      # 網站 2 筆，讀到 2 筆

    def test_mixed_good_and_defect_flagged(self):
        """同一構件良好與劣化並存：劣化為正式紀錄，前期 U=2 提醒「A1引道路堤護欄有良好與劣化並存之檢測紀錄(114年)」。"""
        from unittest import mock
        from bridgefill.site import scan as scan_mod
        from bridgefill.site.pages import DEFECT, InspectionPage
        main = ComponentRow('引道路堤護欄', 'approach_guard', {'引道路堤護欄位置': '橋頭'}, '2 1 2 2', DEFECT, 2,
                            'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_list/component_form,approach_guard/'
                            'component_id,1/inspect_id,9/inventory_id,22489/from,result/view,/', {})
        page = InspectionPage({'橋梁名稱': '四湖N16', '檢測日期': '2025-06-09'}, [main])
        with mock.patch.object(scan_mod, 'parse_inspection', return_value=page):
            result = scan_mod.scan_inspection('', lambda url: self.HTML, read_forms=False, mode='view')
        row = result.rows[0]
        self.assertTrue(row.ok and row.mixed_good)
        self.assertEqual(bl.uninspected_lines(result.to_dict(), 114), ['A1引道路堤護欄有良好與劣化並存之檢測紀錄(114年)'])

    def test_many_entries_not_skipped(self):
        """每一列都要讀到（曾因用 id() 判斷同一列，lxml 物件位址重用而跳過第二筆：網站 2 筆只讀到 1 筆）。"""
        from bridgefill.site.pages import parse_defect_list
        head, *rows = self.HTML.split('<tr>')
        body = ''.join('<tr>' + r.split('</tbody>')[0] for r in rows)
        for n in (1, 5, 40):
            html = '<html><body><table><tbody>' + body * n + '</tbody></table></body></html>'
            self.assertEqual(len(parse_defect_list(html)), 2 * n)


class PhotoRecordEntryTests(unittest.TestCase):
    """實際網頁（四湖N16 前期 2025-06-09 引道路堤護欄橋頭）：良好照片紀錄的按鈕是 inspect_photo/view、inspect_photo/list。"""

    HTML = '''<html><body><table class="simple"><tbody><tr>
      <td><div><span class="der_h">D:</span><span class="der_v">1</span><span class="der_h">E:</span><span class="der_v"></span>
      <span class="der_h">R:</span><span class="der_v"></span><span class="der_h">U:</span><span class="der_v"></span>
      <span class="der_h">劣化類型：</span><span class="der_i"></span></div>
      <div><span class="der_h">建議維修工法ID：</span><span class="der_v"></span></div></td>
      <td><a href="/bms3/inspect/inspect_photo/view/der_id,5699422/inspect_id,135182/component_form,approach_guard/component_id,30858/_popup,1/">檢視</a>
      <a href="/bms3/inspect/inspect_photo/list/der_id,5699422/inspect_id,135182/component_form,approach_guard/component_id,30858/_popup,1/">編輯</a>
      <a href="/bms3/inspect/der/delete/5699422/del_from,der_list/" onclick="return confirmDelete('')">刪除</a></td></tr>
      <tr><td><div><span class="der_h">D:</span><span class="der_v">2</span><span class="der_h">E:</span><span class="der_v">1</span>
      <span class="der_h">R:</span><span class="der_v">2</span><span class="der_h">U:</span><span class="der_v">2</span>
      <span class="der_h">劣化類型：</span><span class="der_i">混凝土剝落、破碎、鋼筋外露、銹蝕</span></div>
      <div><span class="der_h">建議維修工法ID：</span><span class="der_v">1892199</span></div></td>
      <td><a href="inspect/damage/view_damage/der_id,5699438/inspect_id,135182/component_form,approach_guard/component_id,30858/_popup,1/">檢視</a>
      <a href="inspect/damage/edit_damage/der_id,5699438/inspect_id,135182/component_form,approach_guard/component_id,30858/_popup,1/">編輯</a>
      <a href="/bms3/inspect/der/delete/5699438/del_from,der_list/" onclick="return confirmDelete('')">刪除</a></td></tr>
    </tbody></table></body></html>'''

    def test_photo_record_counted(self):
        from bridgefill.site.pages import DEFECT, GOOD, check_count, parse_defect_list
        found = parse_defect_list(self.HTML)
        self.assertEqual([(d.status, d.der_id) for d in found], [(GOOD, '5699422'), (DEFECT, '5699438')])
        self.assertIn('inspect_photo/view', found[0].view_url)
        self.assertEqual(found[0].edit_url, '')                          # 照片紀錄不是劣化表單
        self.assertIn('edit_damage', found[1].edit_url)
        self.assertFalse(any('delete' in (d.view_url + d.edit_url) for d in found))
        main = ComponentRow('引道路堤護欄', 'approach_guard', {'引道路堤護欄位置': '橋頭'}, '2 1 2 2', DEFECT, 2, '', {})
        self.assertTrue(check_count(main, found).ok)


class SpanMetricsTests(unittest.TestCase):
    """前期資料(分跨)各跨標題：跨距分配依 n@L 展開；淨寬取基本資料；全寬取橋孔資料表（善陀橋）。"""

    def test_distribution_string_and_widths(self):
        from bridgefill.core.prior_sheet import _extract_span_metrics, _format_span_metrics_text
        basic = {'distribution': '1@12.1M+1@12M+1@12.2M+1@12.1M+1@12.2M+1@10M+1@12.5M', 'width_min': '5', 'width_max': '5.1',
                 'structures': [{'spans': [{'code': f'S00{i}', 'full_width': '5.4'} for i in range(1, 8)]}]}
        metrics = _extract_span_metrics(basic, {'總橋孔數': '7'})
        self.assertEqual([metrics[n]['length'] for n in range(1, 8)],
                         ['12.1m', '12.0m', '12.2m', '12.1m', '12.2m', '10.0m', '12.5m'])
        self.assertEqual(_format_span_metrics_text(1, metrics), '長度 12.1m｜淨寬 5m~5.1m｜全寬 5.4m')
        repeat = _extract_span_metrics({'distribution': '4@20+1@10', 'width_min': '8', 'width_max': '8'}, {})
        self.assertEqual([repeat[n]['length'] for n in range(1, 6)], ['20m'] * 4 + ['10m'])   # 全是整數：寫整數
        self.assertEqual(repeat[1]['net_width'], '8m')
        listed = _extract_span_metrics({'distribution': ['12.1', '12']}, {})   # 已展開的清單也可以
        self.assertEqual([listed[1]['length'], listed[2]['length']], ['12.1m', '12.0m'])


class CommentListTests(unittest.TestCase):
    """基本資料 →「歷年檢測員意見」：比對ID與基本資料時讀前期意見的橋下淨高（最新一筆是本年度時取前一筆）。"""

    HTML = '''<html><body><table class="simple"><tbody>
    <tr><th>項次</th><th>定期檢測ID</th><th>定期檢測日期</th><th>檢測單位</th><th>檢測人員</th><th>檢測員意見</th></tr>
    <tr><td>1</td><td><a href="#">153886</a></td><td>2026-11-27</td><td>甲顧問</td><td>王測試</td>
      <td><div>1. 橋台木本植物生長，建議三年內清除 橋下淨高:1.18m</div></td></tr>
    <tr><td>2</td><td><a href="#">134943</a></td><td>2025-06-02</td><td>甲顧問</td><td>王測試</td>
      <td><div>1.橋面無設置護欄，建議一年內維護 5.橋下淨高:1.25m</div></td></tr>
    <tr><td>3</td><td><a href="#">73637</a></td><td>2020-07-23</td><td>乙顧問</td><td>王測試</td>
      <td><div>6.橋面板破損鋼筋外露。 橋下淨高1.2m。</div></td></tr>
    </tbody></table></body></html>'''

    def test_parse_and_heights(self):
        from bridgefill.site.pages import comment_list_url, parse_comment_list
        from bridgefill.site.scan import is_read_only_url
        rows = parse_comment_list(self.HTML)
        self.assertEqual([(r['date'], r['inspect_id']) for r in rows],
                         [('2026-11-27', '153886'), ('2025-06-02', '134943'), ('2020-07-23', '73637')])
        self.assertNotIn('王測試', str(rows))                               # 不讀檢測人員姓名
        self.assertEqual([bl.heights_value(r['opinion']) for r in rows], ['1.18', '1.25', '1.20'])   # 含「淨高1.2m」無冒號
        self.assertEqual(comment_list_url('22881'),
                         'https://bms2.iot.gov.tw/bms3/inspect/inspect/comment_list/inventory_id,22881/from,inventory/')   # 不可有 //
        self.assertTrue(is_read_only_url(comment_list_url('22881')))

    def test_basic_step_writes_prior_height(self):
        sources = bl.Sources('22881', {'橋梁名稱': '西螺N6'}, {}, only_basic=True)
        sources.prior_height = '1.25'
        self.assertEqual(bl.build(sources)[1], {'height_prior': '1.25'})
        sources.prior_height = ''
        self.assertEqual(bl.build(sources)[1], {})


class ZeroPlaceholderEntryTests(unittest.TestCase):
    """D=0（構件不存在）的舊紀錄只有「刪除」按鈕，也要算一筆，且絕不產生刪除網址（例：2020 年崙背N59 翼牆）。"""

    PAGE = '''<html><head><base href="https://bms2.iot.gov.tw/bms3/"></head><body>
<table><tr><td>此構件檢測資料</td></tr><tr><td colspan="2"><table class="simple"><tbody>
<tr><td nowrap="nowrap"><div>
 <span class="der_h">D:</span><span class="der_v">0</span>
 <span class="der_h">E:</span><span class="der_v"></span>
 <span class="der_h">R:</span><span class="der_v"></span>
 <span class="der_h">U:</span><span class="der_v"></span>
 <span class="der_h">劣化類型：</span><span class="der_i"></span>
</div><div><span class="der_h">建議維修工法ID：</span><span class="der_v"></span></div></td>
<td width="170" align="right"><a href="/bms3/inspect/der/delete/2722759/del_from,der_list/inspect_id,64815/component_form,wingwall/component_id,41829/from,result/view,/_popup,1/" onclick="return confirmDelete('')" class="_delete btn red">刪除</a></td></tr>
<tr><td nowrap="nowrap"><div>
 <span class="der_h">D:</span><span class="der_v">2</span>
 <span class="der_h">E:</span><span class="der_v">2</span>
 <span class="der_h">R:</span><span class="der_v">1</span>
 <span class="der_h">U:</span><span class="der_v">1</span>
 <span class="der_h">劣化類型：</span><span class="der_i">裂縫</span>
</div><div><span class="der_h">建議維修工法ID：</span><span class="der_v">1732803</span></div></td>
<td width="170" align="right">
<a href="inspect/damage/view_damage/der_id,5421338/inspect_id,64815/component_form,wingwall/component_id,41829/_popup,1/">檢視</a>
<a href="inspect/damage/edit_damage/der_id,5421338/inspect_id,64815/component_form,wingwall/component_id,41829/_popup,1/">編輯</a>
<a href="/bms3/inspect/der/delete/5421338/del_from,der_list/inspect_id,64815/_popup,1/" class="_delete btn red">刪除</a></td></tr>
</tbody></table></td></tr></table></body></html>'''

    def test_zero_entry_counted_without_urls(self):
        from bridgefill.site.pages import DEFECT, parse_defect_list
        found = parse_defect_list(self.PAGE)
        self.assertEqual([d.deru for d in found], ['0___', '2211'])
        zero, defect = found
        self.assertEqual((zero.der_id, zero.view_url, zero.edit_url), ('2722759', '', ''))
        self.assertNotEqual(zero.status, DEFECT)
        self.assertEqual((defect.der_id, defect.method_id, defect.status), ('5421338', '1732803', DEFECT))
        for d in found:
            self.assertNotIn('delete', d.view_url + d.edit_url)
