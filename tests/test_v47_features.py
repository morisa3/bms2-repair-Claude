"""v4.7 針對性單元測試：莿桐N6 空白備註依維修工法配對、排程四層指紋穩定保護、良好／無法檢測詳細資料連結。"""
import unittest
from datetime import datetime, time, timedelta

from bridgefill.core.matching import match_scans
from bridgefill.core.scheduler import (
    STATUS_DONE, STATUS_DRIFT, STATUS_STABILIZING, WatchItem, WatchQueue, page_fingerprint,
)
from bridgefill.site.pages import ComponentRow, InspectionPage


class BlankPairsMethodMatchingTests(unittest.TestCase):
    """莿桐N6 實際案例：河道兩筆「其他損傷」本期備註空白，工法「其他(雜物清理)」應優先鎖定前期「雜物堆積」。"""

    def test_n6_river_method_matches_debris_not_soil_loss(self):
        keys = {'component_form': 'waterway', 'component_id': '9051', 'inspect_id': '120593', 'inventory_id': '22454'}
        prior = {
            'header': {'橋梁名稱': '莿桐N6', '檢測日期': '2024-04-14'},
            'rows': [{
                'component': '河道', 'label': '', 'keys': keys, 'deru': '2122', 'status': '缺失',
                'repair': '', 'expected': 2, 'columns': {},
                'defects': [
                    {
                        'deru': '2122', 'status': '缺失', 'deterioration': '其他損傷',
                        'method_id': '1596050', 'der_id': '5149742', 'repaired': False,
                        'fields': {
                            'd': '2', 'e': '1', 'r': '2', 'u': '2', 'deterioration': '其他損傷',
                            'd_location': 'A1-下游-0,A2-上游-0', 'method': '混凝土修復，蜂窩及剝落修補，水刀鑿除',
                            'amount': '0.4', 'unit': '立方公尺', 'price': '3000',
                            'remark': 'A1-下游-0,A2-上游-0 土石流失 （1m*0.2m*1m)*2',
                        },
                    },
                    {
                        'deru': '2122', 'status': '缺失', 'deterioration': '其他損傷',
                        'method_id': '1596074', 'der_id': '5149766', 'repaired': False,
                        'fields': {
                            'd': '2', 'e': '1', 'r': '2', 'u': '2', 'deterioration': '其他損傷',
                            'd_location': 'A2-前', 'method': '其他(雜物清理)',
                            'amount': '1', 'unit': '式', 'price': '2000',
                            'remark': 'A2-前 雜物堆積(4m*4m*1m)',
                        },
                    },
                ],
            }],
        }
        cur_keys = {**keys, 'inspect_id': '153929'}
        current = {
            'header': {'橋梁名稱': '莿桐N6', '檢測日期': '2026-11-27'},
            'rows': [{
                'component': '河道', 'label': '', 'keys': cur_keys, 'deru': '2122', 'status': '缺失',
                'repair': '', 'expected': 2, 'columns': {},
                'defects': [
                    {
                        'deru': '2122', 'status': '缺失', 'deterioration': '其他損傷',
                        'method_id': '2314095', 'der_id': '6417332', 'repaired': False,
                        'fields': {
                            'd': '2', 'e': '1', 'r': '2', 'u': '2', 'deterioration': '其他損傷',
                            'd_location': '', 'method': '持續追蹤', 'amount': '1', 'unit': '式', 'price': '', 'remark': '',
                        },
                    },
                    {
                        'deru': '2122', 'status': '缺失', 'deterioration': '其他損傷',
                        'method_id': '2314096', 'der_id': '6417336', 'repaired': False,
                        'fields': {
                            'd': '2', 'e': '1', 'r': '2', 'u': '2', 'deterioration': '其他損傷',
                            'd_location': '', 'method': '其他(雜物清理)', 'amount': '1', 'unit': '式', 'price': '', 'remark': '',
                        },
                    },
                ],
            }],
        }
        res = match_scans(prior, current)
        by_cur = {p.current.method_id: p.prior.remark for p in res.pairs if p.current and p.prior}
        self.assertIn('雜物堆積', by_cur['2314096'])
        self.assertIn('土石流失', by_cur['2314095'])


class WatchQueueFingerprintGuardTests(unittest.TestCase):
    """#6 排程四層保護：空殼保護、指紋變動重計、2分鐘短確認間隔、掃後變動偵測。"""

    def test_zero_record_guard_and_fingerprint_drift(self):
        q = WatchQueue(start_time=time(13, 0), end_time=time(18, 0), interval_minutes=10, stabilize_minutes=5, enabled=True)
        q.add_items([{'name': '平和橋', 'inventory_id': '100231', 'sheet': '北港'}])
        item = q.items[0]
        t0 = datetime(2026, 11, 27, 15, 30, 0)

        # 1. 空殼（deru_rows=0）：即使等滿 10 分鐘也不得掃描
        self.assertFalse(q.evaluate_probe(item, True, defect_count=0, now=t0, fingerprint='10:0:0:aaa', deru_rows=0))
        self.assertEqual(item.status, STATUS_STABILIZING)
        self.assertEqual(q.effective_interval_minutes(), 2)  # 進入穩定等待自動切 2 分鐘短間隔
        self.assertFalse(q.evaluate_probe(item, True, defect_count=0, now=t0 + timedelta(minutes=10), fingerprint='10:0:0:aaa', deru_rows=0))

        # 2. 開始收到 5 筆缺失 → 進入穩定計時
        self.assertFalse(q.evaluate_probe(item, True, defect_count=5, now=t0 + timedelta(minutes=12), fingerprint='10:4:5:bbb', deru_rows=4))
        # 3. 4 分鐘後筆數仍為 5，但頁面指紋變了（例如新增良好構件或修改 DERU）→ 重設穩定計時，絕不掃描！
        self.assertFalse(q.evaluate_probe(item, True, defect_count=5, now=t0 + timedelta(minutes=16), fingerprint='10:6:5:ccc', deru_rows=6))
        # 4. 3 分鐘後指紋未變，但未滿 5 分鐘緩衝 → 續等
        self.assertFalse(q.evaluate_probe(item, True, defect_count=5, now=t0 + timedelta(minutes=19), fingerprint='10:6:5:ccc', deru_rows=6))
        # 5. 滿 5 分鐘指紋完全一致 → 放行掃描
        self.assertTrue(q.evaluate_probe(item, True, defect_count=5, now=t0 + timedelta(minutes=21), fingerprint='10:6:5:ccc', deru_rows=6))
        q.mark_done(item, now=t0 + timedelta(minutes=22), fingerprint='10:6:5:ccc')
        self.assertEqual(item.status, STATUS_DONE)

        # 6. 掃後變動偵測：網站後來外檢又補傳第 6 筆 → check_drift 標為 STATUS_DRIFT
        self.assertFalse(q.check_drift(item, '10:6:5:ccc', defect_count=5))
        self.assertTrue(q.check_drift(item, '10:6:6:ddd', defect_count=6))
        self.assertEqual(item.status, STATUS_DRIFT)
        self.assertIn(item, q.pending_items())

    def test_page_fingerprint_changes_on_row_or_opinion_update(self):
        r1 = ComponentRow('河道', 'waterway', {}, '2122', '缺失', 2, '', {'component_form': 'waterway', 'component_id': '1'})
        r2 = ComponentRow('橋台', 'abutment', {}, '1000', '良好', 1, '', {'component_form': 'abutment', 'component_id': '2'})
        p1 = InspectionPage(header={'檢測日期': '2026-11-27', '檢測員意見': ''}, rows=[r1, r2])
        fp1, deru1, def1 = page_fingerprint(p1)
        self.assertEqual((deru1, def1), (2, 2))
        p2 = InspectionPage(header={'檢測日期': '2026-11-27', '檢測員意見': '1. 河道淤積'}, rows=[r1, r2])
        fp2, _, _ = page_fingerprint(p2)
        self.assertNotEqual(fp1, fp2)

    def test_standalone_access_save_and_write_only(self):
        """v4.7 ⑤ 下橋路徑：支援無掃描日期獨立存檔，以及單獨寫入本機 Excel／Google 試算表總表不影響其他欄位。"""
        import tempfile
        from pathlib import Path
        from openpyxl import Workbook, load_workbook
        from bridgefill.core import access as ac, bridge_list as bl
        from bridgefill.core.google_sync import GoogleSheetClient

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. 無掃描日期獨立存檔／讀回
            val = ac.Access(level='C', positions=['A1下游側'], method='架設二截梯', water=['長筒雨鞋'], note='上下游有爬梯')
            ac.save(tmp, '莿桐N6', '', val)
            loaded = ac.load(tmp, '莿桐N6', '')
            self.assertIsNotNone(loaded)
            self.assertEqual((loaded.level, loaded.method), ('C', '架設二截梯'))
            p_txt, a_txt = ac.saved_texts(tmp, '莿桐N6', '')
            self.assertEqual(p_txt, 'C\nA1下游側架設二截梯下橋\n水深需要長筒雨鞋\n上下游有爬梯')
            self.assertEqual(a_txt, '')

            # 2. 單獨寫入本機 Excel 總表（不更動其他欄位）
            xlsx = tmp / '總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '莿桐'
            ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '備註欄', '下橋路徑(ABCD)', '輔助設備(A/B)'])
            ws.append([1, 123456, 'U-01', '莿桐N6', '人工既有資料', '', ''])
            wb.save(xlsx)

            summary = bl.write_access_only(xlsx, '123456', 'U-01', '莿桐N6', p_txt, a_txt, only='莿桐')
            self.assertIn('莿桐N6', summary)
            wb2 = load_workbook(xlsx)
            self.assertEqual(wb2['莿桐']['E2'].value, '人工既有資料')
            self.assertEqual(wb2['莿桐']['F2'].value, p_txt)
            self.assertIsNone(wb2['莿桐']['G2'].value)

            # 3. GoogleSheetClient.sync_access_only payload 僅更新 path / aux
            captured = {}
            client = GoogleSheetClient('https://script.google.com/macros/s/test/exec', 'tok')
            client._call = lambda payload: (captured.update(payload) or {'ok': True, 'sheet': '莿桐', 'row': 2, 'report': ['ok']})
            rep = client.sync_access_only('123456', '莿桐N6', 'B\n需用橋檢車檢測', 'B\n橋檢車', sheet='莿桐')
            self.assertEqual(rep, ['ok'])
            self.assertEqual(captured['action'], 'sync_bridge')
            self.assertEqual(captured['system'], {})
            self.assertEqual(captured['values'], {'path': 'B\n需用橋檢車檢測', 'aux': 'B\n橋檢車'})

    def test_lite_js_does_not_hide_search_form_and_shortcuts_renamed(self):
        """v4.7.001.0：定期檢測進階查詢（/search）表單不可被 LITE_JS 隱藏，且快捷選單已更名。"""
        from pathlib import Path
        browser_src = (Path(__file__).resolve().parent.parent / 'bridgefill' / 'ui' / 'browser.py').read_text(encoding='utf-8')
        self.assertIn('定期檢測資料進階查詢選項', browser_src)
        self.assertIn('基本資料進階查詢', browser_src)
        self.assertIn(r'/\/der_content\b/i.test(location.pathname)', browser_src)
        self.assertIn("table.querySelector('form, input[type=\"text\"], select')", browser_src)


if __name__ == '__main__':
    unittest.main()
