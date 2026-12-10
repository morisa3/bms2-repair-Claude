"""v4.10.000.0 測試：本機 Excel 總表與 Google 試算表逐橋逐欄比對及批次導入雲端。"""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from bridgefill.core.google_sync import GoogleSheetClient, compare_excel_with_cloud


class ExcelToGoogleSyncTest(unittest.TestCase):
    def test_compare_excel_with_cloud_detects_diffs_skips_formulas_and_builds_import_payload(self):
        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / '115年北雲林總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '西螺'
            ws.append([
                '序號', '二代系統ID', '橋梁編號', '橋梁名稱', '橋梁面積(橋長*淨寬)',
                '新增劣化(U=2)', '本期梁下淨高(m)', '下橋路徑(ABCD)', '輔助設備(A/B)', '系統填寫完成',
            ])
            # 1. 已完成橋梁：有本期新增、淨高、下橋路徑、完成日期、以及公式欄（公式欄必須略過）
            ws.append([1, 22571, 'U-01', '西螺N33', '=10*20', 'A1橋台裂縫', '3.50', 'C\nA1下游側架設二截梯下橋', '', '2026-11-27'])
            # 2. 與雲端完全一致的橋梁
            ws.append([2, 22572, 'U-02', '西螺N34', '=12*15', '無', '2.80', 'D\n徒步下橋', '', '2026-11-26'])
            # 3. 雲端不存在的橋梁
            ws.append([3, 99999, 'U-99', '雲端缺少橋', '', 'A2裂縫', '', '', '', '2026-11-27'])
            wb.save(xlsx)

            cloud_data = {
                'ok': True,
                'title': '115年北雲林自檢橋梁總表',
                'sheets': [{
                    'name': '西螺',
                    'headers': [
                        '序號', '二代系統ID', '橋梁編號', '橋梁名稱', '橋梁面積(橋長*淨寬)',
                        '新增劣化(U=2)', '本期梁下淨高(m)', '下橋路徑(ABCD)', '輔助設備(A/B)', '系統填寫完成',
                    ],
                    'rows': [
                        ['1', '22571', 'U-01', '西螺N33', '200', '舊資料', '', '', '', ''],
                        ['2', '22572', 'U-02', '西螺N34', '180', '無', '2.80', 'D\n徒步下橋', '', '2026-11-26'],
                    ],
                }],
            }

            # 覆蓋差異模式
            diffs = compare_excel_with_cloud(xlsx, cloud_data, fill_blank_only=False)
            self.assertEqual(len(diffs), 3)
            d1, d2, d3 = diffs
            self.assertTrue(d1.completed and d1.matched_cloud)
            diff_labels = [lbl for _, lbl, _, _ in d1.diffs]
            self.assertIn('新增劣化(U=2)', diff_labels)
            self.assertIn('本期梁下淨高(m)', diff_labels)
            self.assertIn('下橋路徑(ABCD)', diff_labels)
            self.assertIn('系統填寫完成', diff_labels)
            self.assertNotIn('橋梁面積(橋長*淨寬)', diff_labels)   # 公式欄必略過
            self.assertNotIn('輔助設備(A/B)', diff_labels)          # Excel 空白必略過

            self.assertTrue(d2.matched_cloud)
            self.assertEqual(d2.diffs, [])                          # 兩邊完全一致

            self.assertFalse(d3.matched_cloud)                      # 雲端查無此橋

            # 僅補齊空白格模式：雲端已有「舊資料」的新增劣化(U=2) 不應覆蓋
            diffs_blank = compare_excel_with_cloud(xlsx, cloud_data, fill_blank_only=True)
            blank_labels = [lbl for _, lbl, _, _ in diffs_blank[0].diffs]
            self.assertNotIn('新增劣化(U=2)', blank_labels)
            self.assertIn('本期梁下淨高(m)', blank_labels)
            self.assertIn('系統填寫完成', blank_labels)

            # 驗證 import_excel_bridge 產出的 sync_bridge payload（done 保留標準 key 讓 Code.gs 橋名上綠底）
            captured = {}
            client = GoogleSheetClient('https://script.google.com/macros/s/test/exec', 'tok')
            client._call = lambda p: (captured.update(p) or {'ok': True, 'sheet': '西螺', 'row': 2, 'report': ['ok']})
            rep = client.import_excel_bridge(d1)
            self.assertEqual(rep, ['ok'])
            self.assertEqual(captured['action'], 'sync_bridge')
            self.assertEqual(captured['sheet'], '西螺')
            self.assertEqual(captured['inventory_id'], '22571')
            self.assertEqual(captured['locked'], [])
            self.assertEqual(captured['values']['done'], '2026-11-27')
            self.assertEqual(captured['values']['new2'], 'A1橋台裂縫')

    def test_good_unable_detail_url_and_extract_edit_urls(self):
        from bridgefill.site.pages import extract_detail_edit_urls
        from bridgefill.ui.ui_constants import row_detail_url

        # 1. 備援網址須含 /view,/ 與完整鍵值
        url = row_detail_url({'keys': {
            'component_form': 'abutment_fund', 'component_id': '46492', 'inspect_id': '153929', 'inventory_id': '22454',
        }})
        self.assertEqual(
            url,
            'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_list/'
            'component_form,abutment_fund/component_id,46492/inspect_id,153929/inventory_id,22454/from,result/view,/',
        )

        # 2. 標準 der_list 解析出第二級 edit_damage 網址且絕不回傳 delete 連結
        html_std = """<html><body><table><tr>
          <td><span class="der_h">D:</span><span class="der_v">1</span></td>
          <td>
            <a href="/bms3/inspect/damage/view_damage/der_id,7788/inspect_id,153929/_popup,1/">檢視</a>
            <a href="/bms3/inspect/damage/edit_damage/der_id,7788/inspect_id,153929/_popup,1/">編輯</a>
            <a href="/bms3/inspect/der/delete/7788/del_from,der_list/">刪除</a>
          </td></tr></table></body></html>"""
        urls = extract_detail_edit_urls(html_std, url)
        self.assertEqual(urls, ['https://bms2.iot.gov.tw/bms3/inspect/damage/edit_damage/der_id,7788/inspect_id,153929/_popup,1/'])

        # 3. onclick 備援連結也能解析且排除 delete
        html_onclick = """<html><body>
          <button onclick="openPop('/bms3/inspect/der/delete/999/')">刪除</button>
          <button onclick="openPop('/bms3/inspect/damage/edit_damage/der_id,999/inspect_id,153929/_popup,1/')">編輯</button>
        </body></html>"""
        urls2 = extract_detail_edit_urls(html_onclick, url)
        self.assertEqual(urls2, ['https://bms2.iot.gov.tw/bms3/inspect/damage/edit_damage/der_id,999/inspect_id,153929/_popup,1/'])


if __name__ == '__main__':
    unittest.main()
