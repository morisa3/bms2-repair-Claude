"""v6.0 完整測試：user_data/schedule 目錄、BMS2 查詢頁解析、增量日期掃描、動態末欄寫入、工作進度溫度計與三段滑軌。"""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from bridgefill.core import bridge_list, local_files, progress_tracker
from bridgefill.core.google_sync import GoogleSheetClient
from bridgefill.core.scheduler import load_list_bridges
from bridgefill.site.pages import parse_inspect_search_page


SAMPLE_BMS2_RESULT_HTML = """<!doctype html>
<html>
<head><base href="https://bms2.iot.gov.tw/bms3/"></head>
<body>
  <div class="title">定期檢測列表</div>
  <div class="count">搜尋結果：9,070筆</div>
  <table>
    <tr>
      <th>項次</th><th>橋梁系統ID</th><th>檢測系統ID</th><th>檢測日期</th>
      <th>檢測單位</th><th>檢測人員</th><th>橋梁名稱</th><th>管理機關</th>
      <th>轄下機關</th><th>所在縣市</th><th>所在區鄉</th><th>道路等級</th>
      <th>路線</th><th>橋梁總長</th><th>橋孔</th><th>結構型式</th><th>檢測時間</th><th></th>
    </tr>
    <tr>
      <td>1</td><td>27185</td><td>154177</td><td>2026-12-05</td>
      <td>鑫盛工程顧問有限公司</td><td>羅世傑</td><td>臺西N2</td><td>雲林縣政府</td>
      <td>臺西鄉公所</td><td>雲林縣</td><td>臺西</td><td>村里道路</td>
      <td>泉州村</td><td>11</td><td>2</td><td>矩形箱涵</td><td>0秒</td>
      <td><a href="/bms3/inspect/inspect/view/inspect_id,154177/">檢視</a>
          <a href="/bms3/inspect/inspect/der_content/inspect_id,154177/">修改</a></td>
    </tr>
    <tr>
      <td>2</td><td>22689</td><td>154163</td><td>2026-12-04</td>
      <td>鑫盛工程顧問有限公司</td><td>曾柏崴</td><td>崙仔橋-649</td><td>雲林縣政府</td>
      <td>二崙鄉公所</td><td>雲林縣</td><td>二崙</td><td>村里道路</td>
      <td>崙仔村</td><td>247.8</td><td>8</td><td>梁式橋</td><td>7時44分</td>
      <td><a href="/bms3/inspect/inspect/view/inspect_id,154163/">檢視</a>
          <a href="/bms3/inspect/inspect/der_content/inspect_id,154163/">修改</a></td>
    </tr>
    <tr>
      <td>3</td><td>99999</td><td>154160</td><td>2026-12-01</td>
      <td>他案顧問</td><td>王小明</td><td>非本總表橋</td><td>南投縣政府</td>
      <td>草屯鎮公所</td><td>南投縣</td><td>草屯</td><td>鄉道</td>
      <td>投1線</td><td>20</td><td>1</td><td>板橋</td><td>20分</td>
      <td><a href="/bms3/inspect/inspect/view/inspect_id,154160/">檢視</a></td>
    </tr>
  </table>
  <div class="pager">
    輸入頁次: <input type="text" value="1">
    <span class="current">1</span>
    <a href="/bms3/inspect/inspect/result/page,2/">2</a>
    <a href="/bms3/inspect/inspect/result/page,3/">3</a>
    <a href="/bms3/inspect/inspect/result/page,454/">...454</a>
  </div>
</body>
</html>
"""


class V60CoreTests(unittest.TestCase):
    def test_ensure_directories_creates_keys_and_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_files.ensure_directories(root)
            self.assertTrue((root / 'user_data' / 'keys').is_dir())
            self.assertTrue((root / 'user_data' / 'schedule').is_dir())

    def test_parse_inspect_search_page(self):
        records, info = parse_inspect_search_page(SAMPLE_BMS2_RESULT_HTML)
        self.assertEqual(len(records), 3)
        self.assertEqual(info['total_count'], 9070)
        self.assertEqual(info['current_page'], 1)
        self.assertEqual(info['total_pages'], 454)
        self.assertIn('/page,2/', info['next_url'])

        r0 = records[0]
        self.assertEqual(r0.inventory_id, '27185')
        self.assertEqual(r0.inspect_id, '154177')
        self.assertEqual(r0.date, '2026-12-05')
        self.assertEqual(r0.bridge, '臺西N2')
        self.assertEqual(r0.township, '臺西')
        self.assertEqual(r0.spans, 2)

        r1 = records[1]
        self.assertEqual(r1.inventory_id, '22689')
        self.assertEqual(r1.spans, 8)
        self.assertEqual(r1.township, '二崙')

    def test_incremental_window_and_schedule_cache(self):
        today = date(2026, 12, 5)
        # 初次無快取 → 今年 01-01 ~ 今日
        self.assertEqual(progress_tracker.next_scan_window(None, today=today), ('2026-01-01', '2026-12-05'))

        # 上次掃描 2026-11-30 → 僅掃 2026-11-30 ~ 2026-12-05
        cache = {'last_scan_date': '2026-11-30', 'records': {}}
        self.assertEqual(progress_tracker.next_scan_window(cache, today=today), ('2026-11-30', '2026-12-05'))

        # 強制完整重掃今年 → 回到 2026-01-01 ~ 2026-12-05
        self.assertEqual(
            progress_tracker.next_scan_window(cache, today=today, full_rescan=True),
            ('2026-01-01', '2026-12-05'),
        )

        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / 'schedule'
            bridges = [
                {'sheet': '01.臺西', 'name': '臺西N2', 'inventory_id': '27185', 'spans': '2'},
                {'sheet': '02.二崙', 'name': '崙仔橋-649', 'inventory_id': '22689', 'spans': '8'},
            ]
            idx = progress_tracker.build_bridge_index(bridges)
            records, _ = parse_inspect_search_page(SAMPLE_BMS2_RESULT_HTML)
            matched, unmatched = progress_tracker.match_search_records_to_bridges(records, idx)
            self.assertEqual(len(matched), 2)
            self.assertEqual(len(unmatched), 1)
            self.assertEqual({m['inventory_id'] for m in matched.values()}, {'27185', '22689'})

            empty_cache = progress_tracker.load_schedule_cache(sdir, '115年北雲林總表')
            merged, changed = progress_tracker.merge_schedule_records(empty_cache, matched, scan_date='2026-12-05')
            self.assertEqual(changed, 2)
            self.assertEqual(merged['first_inspect_date'], '2026-12-04')
            self.assertEqual(merged['last_inspect_date'], '2026-12-05')
            self.assertEqual(merged['last_scan_date'], '2026-12-05')

            saved_path = progress_tracker.save_schedule_cache(sdir, '115年北雲林總表', merged)
            self.assertTrue(saved_path.is_file())
            reloaded = progress_tracker.load_schedule_cache(sdir, '115年北雲林總表')
            self.assertEqual(reloaded['first_inspect_date'], '2026-12-04')
            self.assertEqual(len(reloaded['records']), 2)

    def test_write_inspect_dates_dynamic_last_column_and_load_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '115總表.xlsx'
            wb = Workbook()
            ws1 = wb.active
            ws1.title = '01.臺西'
            ws1.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '跨數', '下橋路徑(ABCD)', '系統填寫完成'])
            ws1.append([1, 27185, 'TX01', '臺西N2', 2, 'D', '2026-12-05'])
            ws1.append([2, 23383, 'TX02', '老雄橋', 1, 'A', None])
            ws2 = wb.create_sheet('02.二崙')
            ws2.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '跨數', '系統填寫完成'])
            ws2.append([1, 22689, 'EL01', '崙仔橋-649', 8, None])
            wb.save(p)

            updates = [
                {'sheet': '01.臺西', 'inventory_id': '27185', 'name': '臺西N2', 'inspect_date': '2026-12-05'},
                {'sheet': '02.二崙', 'inventory_id': '22689', 'name': '崙仔橋-649', 'inspect_date': '2026-12-04'},
            ]
            res = bridge_list.write_inspect_dates(p, updates)
            self.assertEqual(res['updated'], 2)
            self.assertEqual(set(res['columns_added']), {'01.臺西', '02.二崙'})

            # 驗證「系統檢測完成日期」確實動態加在各表最後一欄，不改變既有欄序
            wb2 = load_workbook(p)
            self.assertEqual(wb2['01.臺西'].cell(1, 8).value, '系統檢測完成日期')
            self.assertEqual(wb2['01.臺西'].cell(2, 8).value, '2026-12-05')
            self.assertEqual(wb2['02.二崙'].cell(1, 7).value, '系統檢測完成日期')
            self.assertEqual(wb2['02.二崙'].cell(2, 7).value, '2026-12-04')
            wb2.close()

            # 較舊日期不會覆蓋較新日期
            res2 = bridge_list.write_inspect_dates(p, [
                {'sheet': '01.臺西', 'inventory_id': '27185', 'name': '臺西N2', 'inspect_date': '2026-11-01'},
            ])
            self.assertEqual(res2['updated'], 0)
            self.assertEqual(res2['skipped'], 1)

            # scheduler.load_list_bridges 可讀回 inspect_date 與 spans
            catalog = load_list_bridges(local_path=p)
            by_id = {b['inventory_id']: b for b in catalog['bridges']}
            self.assertEqual(by_id['27185']['inspect_date'], '2026-12-05')
            self.assertEqual(by_id['22689']['inspect_date'], '2026-12-04')
            self.assertEqual(by_id['22689']['spans'], '8')

    def test_dashboard_metrics_weekly_spans_forecast_and_backlog(self):
        bridges = [
            # 已檢測且已填寫（程式）
            {'sheet': '01.臺西', 'name': '臺西N2', 'inventory_id': '27185', 'spans': '4',
             'inspect_date': '2026-11-18', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            # 已檢測但尚未系統填寫（形成待填積壓 10 天）
            {'sheet': '01.臺西', 'name': '老雄橋', 'inventory_id': '23383', 'spans': '6',
             'inspect_date': '2026-11-25', 'done': False, 'done_kind': '', 'access_path': 'C'},
            # 尚未檢測，且為 A 級特殊裝備橋 + 缺 ID
            {'sheet': '01.臺西', 'name': '特殊橋', 'inventory_id': '', 'spans': '10',
             'inspect_date': '', 'done': False, 'done_kind': '', 'access_path': 'A(空拍機)'},
            # 二崙：本週已檢、同事手填
            {'sheet': '02.二崙', 'name': '崙仔橋', 'inventory_id': '22689', 'spans': '10',
             'inspect_date': '2026-12-03', 'done': True, 'done_kind': 'manual', 'access_path': 'B(橋檢車)'},
            # 免檢橋（應排除於分母）
            {'sheet': '02.二崙', 'name': '舊橋(已拆除)', 'inventory_id': '90001', 'spans': '2',
             'exempt': True, 'done_kind': 'exempt'},
        ]
        metrics = progress_tracker.compute_dashboard_metrics(
            bridges,
            {'last_scan_date': '2026-12-05', 'records': {}},
            today=date(2026, 12, 5),
        )
        self.assertEqual(metrics.total, 5)
        self.assertEqual(metrics.exempt, 1)
        self.assertEqual(metrics.active_total, 4)
        self.assertEqual(metrics.inspected_bridges, 3)
        self.assertEqual(metrics.filled_bridges, 2)
        self.assertEqual(metrics.filled_program, 1)
        self.assertEqual(metrics.filled_manual, 1)
        self.assertEqual(metrics.backlog_bridges, 1)
        self.assertEqual(metrics.remaining_bridges, 1)
        self.assertEqual(metrics.total_spans, 30)
        self.assertEqual(metrics.inspected_spans, 20)
        self.assertEqual(metrics.remaining_spans, 10)
        self.assertEqual(metrics.ab_remaining_count, 1)
        self.assertEqual(metrics.missing_id_count, 1)
        self.assertEqual(len(metrics.weekly_spans), 3)
        self.assertEqual(metrics.backlog_list[0]['name'], '老雄橋')
        self.assertEqual(metrics.backlog_list[0]['days_waiting'], 10)
        # 有剩餘 10 孔，近 3 週平均 20/3 = 6.7 孔/週 → 應產出明確預估完工日
        self.assertTrue(bool(metrics.forecast['estimated_finish_date']))
        self.assertGreater(metrics.forecast['recent_4w_spans_per_week'], 0)

    def test_google_client_batch_inspect_dates_single_call(self):
        client = GoogleSheetClient('https://script.google.com/macros/s/test/exec', 'tok123')
        captured = {}

        def fake_call(payload):
            captured.update(payload)
            return {'ok': True, 'updated': 2, 'skipped': 0, 'not_found': 0, 'columns_added': ['01.臺西'], 'report': ['ok']}

        with patch.object(client, '_call', side_effect=fake_call):
            res = client.batch_inspect_dates([
                {'sheet': '01.臺西', 'inventory_id': '27185', 'name': '臺西N2', 'inspect_date': '2026-12-05'},
                {'sheet': '02.二崙', 'inventory_id': '22689', 'name': '崙仔橋', 'inspect_date': '2026-12-04'},
            ])
        self.assertTrue(res['ok'])
        self.assertEqual(captured['action'], 'batch_inspect_dates')
        self.assertEqual(captured['header'], '系統檢測完成日期')
        self.assertEqual(len(captured['items']), 2)


class V60UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_three_segment_mode_slider_and_thermometer_blocks(self):
        from bridgefill.ui.progress_dashboard import ThermometerBarWidget
        from bridgefill.ui.side_compare_dialog import ModeSliderSwitch

        sw = ModeSliderSwitch(('填報作業', '並排檢核', '工作進度溫度計'))
        self.assertEqual(sw.count(), 3)
        self.assertEqual(sw.current_index(), 0)
        seen = []
        sw.modeChanged.connect(seen.append)
        sw.set_index(2, animate=False, emit=True)
        self.assertEqual(sw.current_index(), 2)
        self.assertEqual(seen, [2])
        sw.grab()
        sw.deleteLater()

        t0 = ThermometerBarWidget(0.0)
        t50 = ThermometerBarWidget(50.0)
        t90 = ThermometerBarWidget(90.0)
        t100 = ThermometerBarWidget(100.0)
        self.assertEqual(t0.filled_blocks(), 0)
        self.assertEqual(t50.filled_blocks(), 5)
        self.assertEqual(t90.filled_blocks(), 9)
        self.assertEqual(t100.filled_blocks(), 10)
        for w in (t0, t50, t90, t100):
            w.grab()
            w.deleteLater()

    def test_progress_dashboard_renders_metrics_in_light_and_dark(self):
        from bridgefill.ui import theme
        from bridgefill.ui.progress_dashboard import ProgressDashboardWidget

        owner = type('_Owner', (), {
            'list_mode_changed': lambda *a: None,
            'use_google_profile': lambda *a: None,
            'scan_site_inspect_dates': lambda *a, **kw: None,
            'refresh_cloud_progress': lambda *a, **kw: None,
            'open_bridge_list_target': lambda *a: None,
            'pick_list_file': lambda *a: None,
            'google_settings_dialog': lambda *a: None,
            'export_cloud_xlsx': lambda *a: None,
            'open_schedule_dir': lambda *a: None,
            '_on_list_batch_action_clicked': lambda *a: None,
            'open_new_list_workflow_dialog': lambda *a: None,
        })()
        dash = ProgressDashboardWidget(owner)
        dash.resize(1240, 820)
        metrics = progress_tracker.compute_dashboard_metrics([
            {'sheet': '01.臺西', 'name': '臺西N2', 'inventory_id': '27185', 'spans': '4',
             'inspect_date': '2026-11-20', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '01.臺西', 'name': '老雄橋', 'inventory_id': '23383', 'spans': '6',
             'inspect_date': '2026-11-28', 'done': False, 'done_kind': '', 'access_path': 'C'},
            {'sheet': '02.二崙', 'name': '崙仔橋', 'inventory_id': '22689', 'spans': '8',
             'inspect_date': '2026-12-04', 'done': True, 'done_kind': 'manual', 'access_path': 'B'},
            {'sheet': '02.二崙', 'name': '二崙N9', 'inventory_id': '22700', 'spans': '4',
             'inspect_date': '', 'done': False, 'done_kind': '', 'access_path': 'A'},
        ], {'last_scan_date': '2026-12-05', 'records': {}}, today=date(2026, 12, 5))

        dash.render_metrics(metrics, source_label='115年北雲林自檢橋梁總表', updated_at='11:05')
        self.assertEqual(dash.kpi_insp_big.text(), '75.0%')
        self.assertEqual(dash.kpi_fill_big.text(), '50.0%')
        self.assertEqual(dash.kpi_gap_big.text(), '1 座')
        self.assertEqual(dash.town_table.rowCount(), 3)     # 2 鄉鎮 + 全案合計
        self.assertEqual(dash.week_table.rowCount(), 3)
        self.assertEqual(dash.backlog_table.rowCount(), 1)
        dash.grab()

        theme.apply(self.app, 'dark')
        dash.apply_theme()
        dash.grab()
        theme.apply(self.app, 'light')
        dash.deleteLater()

    def test_scan_site_inspect_dates_end_to_end_progress_and_error_banner(self):
        from PySide6.QtWidgets import QMessageBox, QWidget
        from bridgefill.ui.bridge_list_mixin import BridgeListMixin

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '115總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '01.臺西'
            ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '跨數', '系統填寫完成'])
            ws.append([1, 27185, 'TX01', '臺西N2', 2, None])
            wb.save(p)

            class _Host(BridgeListMixin, QWidget):
                pass

            host = _Host()
            host.buttons = {}
            host.busy = False
            host.stop_requested = False
            host.pairs = []
            host.current_header = {}
            host.schedule_dir = Path(tmp) / 'schedule'
            host.logs = []
            def _log(msg):
                host.logs.append(msg)
                if getattr(host, 'progress_dashboard', None) is not None:
                    host.progress_dashboard.append_log(msg)
            host.log = _log
            host.set_busy = lambda b: setattr(host, 'busy', bool(b))
            host.stop = lambda: setattr(host, 'stop_requested', True)
            host.list_is_google = lambda: False
            host.list_path = lambda: p
            host.google_client = lambda: None
            host.google_profiles = lambda: {}
            host.google_active = lambda: ''
            host.remember_setting = lambda *a: None
            host.list_status_counts = lambda: (1, 1, 0)
            host.pick_list_file = lambda: None
            host.open_bridge_list_target = lambda: None
            host.google_settings_dialog = lambda: None
            host.export_cloud_xlsx = lambda: None
            host.use_google_profile = lambda *a: None
            host._on_list_batch_action_clicked = lambda: None
            host.open_new_list_workflow_dialog = lambda: None

            tab = host.build_list_tab()

            # 1) 成功路徑：確認 BusyProgressDialog 正常執行、無 TypeError、寫入末欄並顯示成功橫幅
            records, _ = parse_inspect_search_page(SAMPLE_BMS2_RESULT_HTML)

            class _FakeFetcherOk:
                def search_by_date_range(self, s, e, *, on_page=None, max_pages=100, stopped=None):
                    if on_page:
                        on_page(1, 2, records[:2], {'total_count': 3, 'total_pages': 2, 'current_page': 1})
                        on_page(2, 2, records[2:], {'total_count': 3, 'total_pages': 2, 'current_page': 2})
                    return {'records': records, 'pages_scanned': 2, 'total_count': 3, 'total_pages': 2, 'stopped_early': False}

            host.fetcher = _FakeFetcherOk()
            with patch.object(QMessageBox, 'information') as m_info, patch.object(QMessageBox, 'warning') as m_warn:
                host.scan_site_inspect_dates()
                self.assertEqual(m_info.call_count, 1)
                self.assertEqual(m_warn.call_count, 0)
            self.assertFalse(host.busy)
            self.assertFalse(host.progress_dashboard.scan_feedback_frame.isHidden())
            self.assertIn('命中 1 座', host.progress_dashboard.scan_feedback_label.text())
            log_text = host.progress_dashboard.log_output.toPlainText()
            self.assertIn('第 1 / 2 頁掃描完成', log_text)
            self.assertIn('第 2 / 2 頁掃描完成', log_text)
            wb2 = load_workbook(p)
            self.assertEqual(wb2['01.臺西'].cell(1, 7).value, '系統檢測完成日期')
            self.assertEqual(wb2['01.臺西'].cell(2, 7).value, '2026-12-05')
            wb2.close()

            # 2) 失敗路徑：確認彈窗警告＋頁面頂部紅色常駐錯誤橫幅＋busy 正確解除
            class _FakeFetcherFail:
                def search_by_date_range(self, *a, **kw):
                    raise RuntimeError('模擬網站連線中斷')

            host.fetcher = _FakeFetcherFail()
            with patch.object(QMessageBox, 'warning') as m_warn:
                host.scan_site_inspect_dates()
                self.assertEqual(m_warn.call_count, 1)
            self.assertFalse(host.busy)
            self.assertFalse(host.progress_dashboard.scan_feedback_frame.isHidden())
            self.assertIn('模擬網站連線中斷', host.progress_dashboard.scan_feedback_label.text())
            tab.deleteLater()
            host.deleteLater()


if __name__ == '__main__':
    unittest.main()


class SpeedWithoutGapWeeksTests(unittest.TestCase):
    """6.0.004：週速度只計有檢測紀錄的週（W07 與 W41 之間的空白週不列入），並分日曆天速度與工作天速率。"""

    def test_gap_weeks_excluded_and_workday_rate(self):
        from datetime import date
        from bridgefill.core.progress_tracker import compute_dashboard_metrics
        bridges = [{'name': '早期橋', 'sheet': '甲', 'spans': 3, 'inspect_date': '2026-02-10'}]   # W07 只有一座
        # W48（11/23～11/29）：週一、週二兩個工作天各 10 孔；W49（11/30～12/06）：週一 20 孔
        for n, (d, sp) in enumerate([('2026-11-23', 10), ('2026-11-24', 10), ('2026-11-30', 20)]):
            bridges.append({'name': f'橋{n}', 'sheet': '甲', 'spans': sp, 'inspect_date': d})
        bridges.append({'name': '未檢橋', 'sheet': '甲', 'spans': 60})
        m = compute_dashboard_metrics(bridges, {}, today=date(2026, 12, 6))     # 週日：W49 算滿 7 天
        fc = m.forecast
        self.assertEqual(fc['active_weeks'], 3)
        self.assertEqual(fc['work_days'], 4)
        self.assertAlmostEqual(fc['overall_calendar_rate'], round(43 / 21, 1))  # 3 個有效週 × 7 天，空白週不計
        self.assertAlmostEqual(fc['overall_spans_per_week'], round(43 / 21 * 7, 1))
        self.assertAlmostEqual(fc['overall_workday_rate'], round(43 / 4, 1))
        # 日曆天版（每日工作不休假）與工作日版（週休二日＋扣國定假）同以實際出勤均速 10.75 孔/日計算：
        # 60 ÷ 10.75 = 6 天 → 日曆天版 2026-12-12（必快於工作日版 2026-12-14，跨 8 天）
        self.assertEqual(fc['estimated_days'], 6)
        self.assertEqual(fc['estimated_finish_date'], '2026-12-12')
        self.assertEqual(fc['estimated_workdays'], 6)
        self.assertEqual(fc['workday_calendar_days'], 8)
        self.assertEqual(fc['estimated_finish_date_workday'], '2026-12-14')      # 12/7 起 6 個工作天（週一至週五）
        self.assertLessEqual(fc['estimated_finish_date'], fc['estimated_finish_date_workday'])

    def test_current_week_counts_only_to_today(self):
        from datetime import date
        from bridgefill.core.progress_tracker import compute_dashboard_metrics
        bridges = [{'name': 'A', 'sheet': '甲', 'spans': 14, 'inspect_date': '2026-11-30'},
                   {'name': 'B', 'sheet': '甲', 'spans': 10}]
        fc = compute_dashboard_metrics(bridges, {}, today=date(2026, 12, 1)).forecast   # 週二：本週只算 2 天
        self.assertAlmostEqual(fc['recent_calendar_rate'], 7.0)


class V63HolidayForecastAndMonthlyStatsTests(unittest.TestCase):
    """v6.3：工作日版扣除週末與台灣國定假日、日曆天版分開顯示，以及月份統計＋各鄉鎮單月完成數切換。"""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_workday_forecast_skips_weekends_and_taiwan_national_holidays(self):
        # 2026-12-25 (週五 行憲紀念日) 與 2027-01-01 (週五 元旦) 皆為平日國定假日
        self.assertFalse(progress_tracker.is_workday(date(2026, 12, 25)))
        self.assertFalse(progress_tracker.is_workday(date(2027, 1, 1)))
        self.assertFalse(progress_tracker.is_workday(date(2026, 12, 26)))  # 週六
        self.assertTrue(progress_tracker.is_workday(date(2026, 12, 24)))   # 週四

        # 從 2026-12-23 (週三) 起算 6 個工作日：
        # 12/24(1) → [12/25國定假, 12/26六, 12/27日] → 12/28(2), 12/29(3), 12/30(4), 12/31(5)
        # → [1/1元旦, 1/2六, 1/3日] → 2027-01-04(6)
        finish, skipped = progress_tracker._add_workdays(date(2026, 12, 23), 6)
        self.assertEqual(finish, date(2027, 1, 4))
        self.assertEqual(skipped, 2)

        # 端到端 compute_dashboard_metrics 驗證工作日版 vs 日曆天版分開計算
        bridges = [
            {'sheet': '01.臺西', 'name': '甲橋', 'spans': '10', 'inspect_date': '2026-12-21', 'done': True, 'done_kind': 'program'},
            {'sheet': '01.臺西', 'name': '乙橋', 'spans': '10', 'inspect_date': '2026-12-22', 'done': True, 'done_kind': 'program'},
            {'sheet': '01.臺西', 'name': '待檢橋', 'spans': '60', 'inspect_date': '', 'done': False},
        ]
        m = progress_tracker.compute_dashboard_metrics(bridges, {}, today=date(2026, 12, 23))
        fc = m.forecast
        # 均速 20 孔 / 2 出勤天 = 10.0 孔/出勤日 → 60 孔需 6 天出勤：
        # - 工作日版（週休二日＋扣 12/25 與 1/1 國定假）：需 6 工作日、跨 12 天 → 2027-01-04
        # - 日曆天版（每日工作不休假）：需 6 天（0.9 週）→ 2026-12-29（必快於工作日版！）
        self.assertEqual(fc['estimated_workdays'], 6)
        self.assertEqual(fc['workday_calendar_days'], 12)
        self.assertEqual(fc['workday_holidays_skipped'], 2)
        self.assertEqual(fc['estimated_finish_date_workday'], '2027-01-04')
        self.assertEqual(fc['estimated_days'], 6)
        self.assertEqual(fc['estimated_finish_date'], '2026-12-29')
        self.assertLess(fc['estimated_finish_date'], fc['estimated_finish_date_workday'])
        self.assertLess(fc['estimated_days'], fc['workday_calendar_days'])

    def test_monthly_breakdown_by_township_and_dashboard_switching(self):
        from bridgefill.ui import theme
        from bridgefill.ui.progress_dashboard import ProgressDashboardWidget

        bridges = [
            {'sheet': '01.臺西', 'name': '臺西N1', 'inventory_id': '27181', 'spans': '4',
             'inspect_date': '2026-11-10', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '01.臺西', 'name': '老雄橋', 'inventory_id': '23383', 'spans': '6',
             'inspect_date': '2026-11-24', 'done': False, 'done_kind': '', 'access_path': 'C'},
            {'sheet': '02.二崙', 'name': '崙仔橋', 'inventory_id': '22689', 'spans': '8',
             'inspect_date': '2026-11-18', 'done': True, 'done_kind': 'manual', 'access_path': 'B'},
            {'sheet': '02.二崙', 'name': '二崙N3', 'inventory_id': '22701', 'spans': '10',
             'inspect_date': '2026-12-03', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '03.西螺', 'name': '西螺N1', 'inventory_id': '25001', 'spans': '12',
             'inspect_date': '', 'done': False, 'done_kind': '', 'access_path': 'A'},
        ]
        m = progress_tracker.compute_dashboard_metrics(
            bridges, {'last_scan_date': '2026-12-05', 'records': {}}, today=date(2026, 12, 5)
        )
        self.assertEqual(m.available_months, ['2026-12', '2026-11'])
        nov = m.by_month['2026-11']
        self.assertEqual(nov['inspected'], 3)
        self.assertEqual(nov['inspected_spans'], 18)
        self.assertEqual(nov['filled'], 2)
        self.assertEqual(nov['filled_program'], 1)
        self.assertEqual(nov['filled_manual'], 1)
        self.assertEqual(nov['backlog'], 1)
        nov_by_sheet = {s['sheet']: s for s in nov['by_sheet']}
        self.assertEqual(nov_by_sheet['01.臺西']['inspected'], 2)
        self.assertEqual(nov_by_sheet['01.臺西']['inspected_spans'], 10)
        self.assertEqual(nov_by_sheet['01.臺西']['backlog'], 1)
        self.assertEqual(nov_by_sheet['02.二崙']['inspected'], 1)
        self.assertEqual(nov_by_sheet['02.二崙']['filled_manual'], 1)
        self.assertEqual(nov_by_sheet['03.西螺']['inspected'], 0)

        dec = m.by_month['2026-12']
        self.assertEqual(dec['inspected'], 1)
        self.assertEqual(dec['inspected_spans'], 10)
        dec_by_sheet = {s['sheet']: s for s in dec['by_sheet']}
        self.assertEqual(dec_by_sheet['02.二崙']['inspected'], 1)
        self.assertEqual(dec_by_sheet['02.二崙']['cum_inspected'], 2)

        owner = type('_Owner', (), {k: (lambda *a, **kw: None) for k in (
            'list_mode_changed', 'use_google_profile', 'scan_site_inspect_dates',
            'refresh_cloud_progress', 'open_bridge_list_target', 'pick_list_file',
            'google_settings_dialog', 'export_cloud_xlsx', 'open_schedule_dir',
            '_on_list_batch_action_clicked', 'open_new_list_workflow_dialog',
        )})()
        dash = ProgressDashboardWidget(owner)
        dash.resize(1320, 860)
        dash.render_metrics(m, source_label='測試總表', updated_at='21:20')

        # 預設為總體統計，且 Card 4 同時顯示工作日版與日曆天版預估完成日期
        self.assertEqual(dash.current_stats_scope()[0], 'overall')
        self.assertEqual(dash.kpi_eta_work_date.text(), m.forecast['estimated_finish_date_workday'])
        self.assertEqual(dash.kpi_eta_cal_date.text(), m.forecast['estimated_finish_date'])
        self.assertEqual(dash.town_table.columnCount(), 8)

        # 切換至 2026-11 月份統計
        dash.set_stats_scope('monthly', '2026-11')
        self.assertEqual(dash.current_stats_scope(), ('monthly', '2026-11'))
        self.assertEqual(dash.kpi_insp_big.text(), '3 座')
        self.assertEqual(dash.kpi_fill_big.text(), '2 座')
        self.assertEqual(dash.kpi_gap_big.text(), '1 座')
        self.assertEqual(dash.town_table.columnCount(), 7)
        self.assertEqual(dash.town_table.rowCount(), 4)  # 3 鄉鎮 + 合計
        self.assertEqual(dash.town_table.item(0, 2).text(), '2 座｜10 孔')
        self.assertEqual(dash.town_table.item(1, 2).text(), '1 座｜8 孔')
        self.assertEqual(dash.town_table.item(2, 2).text(), '0')
        self.assertEqual(dash.week_table.rowCount(), 2)  # 2026-12, 2026-11
        self.assertEqual(dash.backlog_table.rowCount(), 1)

        # 點選右表第一列（2026-12）快速切換月份
        dash._on_week_table_clicked(0, 0)
        self.assertEqual(dash.current_stats_scope(), ('monthly', '2026-12'))
        self.assertEqual(dash.kpi_insp_big.text(), '1 座')
        self.assertEqual(dash.backlog_table.rowCount(), 0)

        # 切回總體統計並在深色主題下正常渲染
        dash.set_stats_scope('overall')
        self.assertEqual(dash.current_stats_scope()[0], 'overall')
        self.assertEqual(dash.town_table.columnCount(), 8)
        self.assertEqual(dash.kpi_insp_big.text(), '80.0%')
        theme.apply(self.app, 'dark')
        dash.apply_theme()
        dash.grab()
        theme.apply(self.app, 'light')
        dash.deleteLater()

    def test_v65_center_view_switcher_township_filters_and_six_week_pager(self):
        from bridgefill.ui.progress_dashboard import ProgressDashboardWidget

        # 8 週紀錄 + 3 座已檢未填 + 4 座尚未檢測（含 A/B 裝備與缺 ID）
        bridges = [
            {'sheet': '13.莿桐', 'serial': '1', 'name': '莿桐1', 'inventory_id': '27101', 'spans': '4', 'inspect_date': '2026-10-20', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '13.莿桐', 'serial': '2', 'name': '莿桐2', 'inventory_id': '27102', 'spans': '6', 'inspect_date': '2026-10-28', 'done': True, 'done_kind': 'manual', 'access_path': 'C'},
            {'sheet': '13.莿桐', 'serial': '3', 'name': '莿桐待填', 'inventory_id': '27103', 'spans': '8', 'inspect_date': '2026-11-04', 'done': False, 'access_path': 'D'},
            {'sheet': '13.莿桐', 'serial': '4', 'name': '莿桐未檢A', 'inventory_id': '27104', 'spans': '12', 'inspect_date': '', 'done': False, 'access_path': 'A(空拍機)'},
            {'sheet': '14.西螺', 'serial': '1', 'name': '西螺1', 'inventory_id': '25001', 'spans': '10', 'inspect_date': '2026-11-11', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '14.西螺', 'serial': '2', 'name': '西螺待填', 'inventory_id': '25002', 'spans': '12', 'inspect_date': '2026-11-18', 'done': False, 'access_path': 'C'},
            {'sheet': '14.西螺', 'serial': '3', 'name': '西螺未檢無ID', 'inventory_id': '', 'spans': '8', 'inspect_date': '', 'done': False, 'access_path': 'D'},
            {'sheet': '15.二崙', 'serial': '1', 'name': '二崙1', 'inventory_id': '22689', 'spans': '16', 'inspect_date': '2026-11-25', 'done': True, 'done_kind': 'manual', 'access_path': 'B(橋檢車)'},
            {'sheet': '15.二崙', 'serial': '2', 'name': '二崙待填', 'inventory_id': '22701', 'spans': '20', 'inspect_date': '2026-12-03', 'done': False, 'access_path': 'D'},
            {'sheet': '15.二崙', 'serial': '3', 'name': '二崙3', 'inventory_id': '22709', 'spans': '14', 'inspect_date': '2026-12-07', 'done': True, 'done_kind': 'program', 'access_path': 'D'},
            {'sheet': '98.加強', 'serial': '1', 'name': '加強未檢B', 'inventory_id': '98001', 'spans': '22', 'inspect_date': '', 'done': False, 'access_path': 'B(橋檢車)'},
            {'sheet': '98.加強', 'serial': '2', 'name': '加強未檢2', 'inventory_id': '98002', 'spans': '18', 'inspect_date': '', 'done': False, 'access_path': '委外檢測，無法得到下橋方式'},
        ]
        m = progress_tracker.compute_dashboard_metrics(
            bridges, {'last_scan_date': '2026-12-07', 'records': {}}, today=date(2026, 12, 7)
        )
        self.assertEqual(len(m.weekly_spans), 8)
        self.assertEqual(len(m.backlog_list), 3)
        self.assertEqual(len(m.uninspected_list), 4)

        owner = type('_Owner', (), {k: (lambda *a, **kw: None) for k in (
            'list_mode_changed', 'use_google_profile', 'scan_site_inspect_dates',
            'refresh_cloud_progress', 'open_bridge_list_target', 'pick_list_file',
            'google_settings_dialog', 'export_cloud_xlsx', 'open_schedule_dir',
            '_on_list_batch_action_clicked', 'open_new_list_workflow_dialog',
        )})()
        dash = ProgressDashboardWidget(owner)
        dash.resize(1340, 860)
        dash.render_metrics(m, source_label='測試總表', updated_at='22:45')

        # 1) 精簡按鈕文字與說明按鈕到位
        self.assertIn('更新最新檢測進度', dash.btn_scan_dates.text())
        self.assertEqual(dash.chk_full_rescan.text(), '重新掃描')
        self.assertEqual(dash.btn_open_target.text(), '開啟試算表')
        self.assertEqual(dash.btn_cloud_cfg.text(), '同步設定')
        self.assertEqual(dash.btn_cloud_export.text(), '輸出Excel檔…')
        self.assertIn('規則與顏色說明', dash.btn_rules_help.text())
        self.assertIn('說明', dash.btn_eta_help.text())

        # 2) 超過 6 週自動啟用 6 週分頁切換（8 週 → 第 1 頁 6 週、第 2 頁 2 週、全部模式 8 週）
        self.assertFalse(dash.week_pager_bar.isHidden())
        self.assertEqual(dash.week_table.rowCount(), 6)
        dash._step_week_page(1)
        self.assertEqual(dash.week_table.rowCount(), 2)
        dash.btn_week_show_all.setChecked(True)
        self.assertEqual(dash.week_table.rowCount(), 8)
        dash.btn_week_show_all.setChecked(False)
        self.assertEqual(dash.week_table.rowCount(), 2)

        # 3) 中央視圖直接切換「已檢測未填寫清單」與鄉鎮篩選
        dash.set_center_view('backlog')
        self.assertEqual(dash.current_center_view(), 'backlog')
        self.assertEqual(dash.center_stack.currentIndex(), 1)
        self.assertEqual(dash.backlog_table.rowCount(), 3)
        dash.set_backlog_sheet_filter('13.莿桐')
        self.assertEqual(dash.backlog_table.rowCount(), 1)
        self.assertEqual(dash.backlog_table.item(0, 2).text(), '莿桐待填')
        dash.set_backlog_sheet_filter('')
        self.assertEqual(dash.backlog_table.rowCount(), 3)

        # 4) 中央視圖直接切換「尚未檢測橋梁清單」、鄉鎮篩選與 A/B 裝備／缺 ID 篩選
        dash.set_center_view('uninspected')
        self.assertEqual(dash.current_center_view(), 'uninspected')
        self.assertEqual(dash.center_stack.currentIndex(), 2)
        self.assertEqual(dash.uninsp_table.rowCount(), 4)
        dash.set_uninspected_sheet_filter('98.加強')
        self.assertEqual(dash.uninsp_table.rowCount(), 2)
        dash.set_uninspected_sheet_filter('')
        dash.chk_uninsp_ab.setChecked(True)
        self.assertEqual(dash.uninsp_table.rowCount(), 2)
        dash.chk_uninsp_ab.setChecked(False)
        dash.chk_uninsp_noid.setChecked(True)
        self.assertEqual(dash.uninsp_table.rowCount(), 1)
        self.assertEqual(dash.uninsp_table.item(0, 2).text(), '西螺未檢無ID')
        dash.chk_uninsp_noid.setChecked(False)

        # 5) 收合與展開資料區
        dash.center_collapse_btn.setChecked(False)
        self.assertTrue(dash.center_stack.isHidden())
        dash.set_center_view('overview', expand=True)
        self.assertFalse(dash.center_stack.isHidden())
        self.assertEqual(dash.center_stack.currentIndex(), 0)
        dash.deleteLater()

    def test_v66_no_new_defect_completeness_view_and_u3_auto_import(self):
        from bridgefill.core import list_fields
        from bridgefill.core.custom_schema import SheetSchema
        from bridgefill.core.matching import Defect, Pair
        from bridgefill.core.opinion import Entry
        from bridgefill.core.review import Review
        from bridgefill.ui.custom_fields_mixin import CustomFieldsMixin
        from bridgefill.ui.progress_dashboard import ProgressDashboardWidget
        from PySide6.QtWidgets import QWidget

        # 1) 本期無新增 U=2 劣化時寫入「本期無新增劣化」，U≧3 維持原樣不鎖定
        src = list_fields.Sources(
            inventory_id='27101',
            header={'橋梁名稱': '莿桐一號橋', '檢測日期': '2026-12-07'},
            prior_items=[],
            new_items=[],
            current_entries=[],
        )
        _, vals, _ = list_fields.build(src)
        self.assertEqual(vals['new2'], list_fields.NO_NEW_DEFECT_TEXT)
        self.assertEqual(vals['new3'], '無')

        # 2) 非跨水橋判讀（陸橋橋名／道路跨越物體免檢淨高，水系橋需檢淨高）
        self.assertTrue(progress_tracker.is_non_water_bridge('莿桐陸橋', ''))
        self.assertTrue(progress_tracker.is_non_water_bridge('平交道橋', '省道台1線'))
        self.assertFalse(progress_tracker.is_non_water_bridge('新虎尾溪橋', '新虎尾溪'))
        self.assertFalse(progress_tracker.is_non_water_bridge('農路排水橋', '農路排水溝'))

        # 3) 本機 Excel 端到端讀取＋表單完整性檢核＋中央「已填寫橋梁清單」雙層篩選
        schema = SheetSchema()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '115完整性總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '13.莿桐'
            ws.append([
                '序號', '二代系統ID', '橋梁名稱', '跨數', '跨越物體', '下橋路徑(ABCD)', '輔助設備(A/B)',
                '115年新增劣化(U=2)', '本期梁下淨高(m)', '護欄高度不足(是/否)', '橋下堆積物(是/否)',
                '疑似鹽害橋梁(是/否)', '六張基本照片拍攝(是/否)',
                '橋名牌損壞、遺失\n或內容錯誤', '是否有限重牌', '基本資料變動', '應維修構件', '應維修\n處理建議',
                '系統填寫完成',
            ])
            ws.append([
                1, 27101, '莿桐一號橋', 4, '新虎尾溪', 'D', '',
                '本期無新增劣化', '3.20', '否', '否', '否', '是',
                '良好', '否', '無', '無', '無', '2026-12-01',
            ])
            ws.append([
                2, 27102, '莿桐高架陸橋', 6, '省道台1線', 'A(空拍機)', '空拍機',
                '1.S1橋面板裂縫(115年)', '', '否', '否', '否', '是',
                '良好', '否', '無', '無', '無', '2026-12-02',
            ])
            ws.append([
                3, 27103, '莿桐缺漏橋', 3, '濁水溪排水', 'B(橋檢車)', '',
                '無', 'H=_m', '否', '', '否', '否',
                '良好', '否', '', '', '', '2026-12-03',
            ])
            wb.save(p)

            cat = load_list_bridges(local_path=p)
            m = progress_tracker.compute_dashboard_metrics(
                cat['bridges'], {'last_scan_date': '2026-12-07', 'records': {}},
                today=date(2026, 12, 7), schema=schema,
            )
            self.assertEqual(len(m.filled_list), 3)
            self.assertEqual(m.complete_bridges, 2)
            self.assertEqual(m.incomplete_bridges, 1)
            inc = next(i for i in m.filled_list if i['name'] == '莿桐缺漏橋')
            self.assertEqual(set(inc['issue_codes']), {'aux', 'defect', 'height', 'custom', 'flags'})
            self.assertIn('應維修構件', inc['missing_custom_names'])
            self.assertIn('基本資料變動', inc['missing_custom_names'])
            self.assertTrue(inc['photos_no'])

            owner = type('_Owner', (), {k: (lambda *a, **kw: None) for k in (
                'list_mode_changed', 'use_google_profile', 'scan_site_inspect_dates',
                'refresh_cloud_progress', 'open_bridge_list_target', 'pick_list_file',
                'google_settings_dialog', 'export_cloud_xlsx', 'open_schedule_dir',
                '_on_list_batch_action_clicked', 'open_new_list_workflow_dialog',
            )})()
            dash = ProgressDashboardWidget(owner)
            dash.resize(1360, 860)
            dash.render_metrics(m, source_label='測試總表', updated_at='23:40')
            dash.set_center_view('filled')
            self.assertEqual(dash.current_center_view(), 'filled')
            self.assertEqual(dash.filled_table.rowCount(), 3)
            dash.set_filled_issue_filter('incomplete')
            self.assertEqual(dash.filled_table.rowCount(), 1)
            self.assertIn('缺自訂(3)', dash.filled_table.item(0, 6).text())
            self.assertIn('應維修構件', dash.filled_table.item(0, 6).toolTip())
            dash.set_filled_issue_filter('complete')
            self.assertEqual(dash.filled_table.rowCount(), 2)
            dash.deleteLater()

            # 4) U≧3 自動導入 ⑤ 自訂項目（有 U≧3 自動帶構件與工法、無 U≧3 帶「無」、手動修改後不覆蓋、force=True 可重帶）
            class _CustomHost(CustomFieldsMixin, QWidget):
                pass

            ch = _CustomHost()
            ch.review_dir = Path(tmp) / 'review'
            ch.review_dir.mkdir(parents=True, exist_ok=True)
            ch.init_custom_schema(Path(tmp))
            ch.review = Review(bridge='二崙N37', current_date='2026-12-07')
            ch.inventory = '22689'
            ch.current_header = {'橋梁編號': 'EL37'}
            ch.access_bridge = None
            ch._effective_access_bridge = lambda: {'name': '二崙N37', 'date': '2026-12-07', 'standalone': False}
            ch.write_access_to_list = lambda: None
            u3_def = Defect(
                period='本期', row=('f', '1'), component='橋面板', label='S1',
                deru='3 2 3 3', deterioration='混凝土剝落鋼筋外露',
                fields={'method': '混凝土修復，鋼筋銹蝕處理，水刀鑿除', 'u': '3', 'remark': 'S1 混凝土剝落鋼筋外露。(2m*1m)'},
            )
            p_u3 = Pair(kind='新增', prior=None, current=u3_def)
            ch.pairs = [p_u3]
            ch.planned_values = None
            custom_box = ch.build_custom_box()
            self.assertIsNotNone(custom_box)

            ch.load_custom_for_access()
            self.assertIn('橋面板', ch.custom_field_values.get('repair_members', ''))
            self.assertIn('混凝土修復', ch.custom_field_values.get('repair_advice', ''))

            # 手動修改後再次觸發不覆蓋，按「重新帶入」force=True 才重帶
            ch._set_custom_value('repair_members', '人工微調構件', manual=True)
            ch.auto_fill_urgent_custom_fields(force=False)
            self.assertEqual(ch.custom_field_values['repair_members'], '人工微調構件')
            ch.auto_fill_urgent_custom_fields(force=True)
            self.assertIn('橋面板', ch.custom_field_values['repair_members'])

            # 若本期沒有 U≧3 缺失 → 自動帶入「無」
            u2_def = Defect(
                period='本期', row=('f', '2'), component='橋面板', label='S2',
                deru='2 2 1 2', deterioration='混凝土裂縫',
                fields={'method': '建議持續觀測', 'u': '2', 'remark': 'S2 混凝土裂縫。(1m)'},
            )
            ch.pairs = [Pair(kind='新增', prior=None, current=u2_def)]
            ch.auto_fill_urgent_custom_fields(force=False)
            self.assertEqual(ch.custom_field_values['repair_members'], '無')
            self.assertEqual(ch.custom_field_values['repair_advice'], '無')
            ch.deleteLater()


class V661ExemptAndStrikethroughTests(unittest.TestCase):
    """v6.6.1：五類異動免檢規則（已拆除／已改建／重複建檔／移交／已損毀）＋刪除線辨識＋匯出 Excel 保留刪除線與底色。"""

    def test_five_exempt_categories_and_strikethrough_in_excel(self):
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from bridgefill.core.scheduler import load_list_bridges, find_exempt_reason
        from bridgefill.core.progress_tracker import compute_dashboard_metrics

        # 單獨檢查五類關鍵字與刪除線
        self.assertEqual(find_exempt_reason('資料標示已拆除'), '已拆除')
        self.assertEqual(find_exempt_reason('原橋改建'), '原橋改建')
        self.assertEqual(find_exempt_reason('橋梁已改建'), '已改建')
        self.assertEqual(find_exempt_reason('重複建檔'), '重複建檔')
        self.assertEqual(find_exempt_reason('待移交'), '待移交')
        self.assertEqual(find_exempt_reason('已移交'), '已移交')
        self.assertEqual(find_exempt_reason('標示已損毀'), '已損毀')
        self.assertEqual(find_exempt_reason('', '測試橋', '', name_strike=True), '刪除線異動')
        # 改建中（尚有實際檢測與系統填寫）不可誤判為免檢
        self.assertEqual(find_exempt_reason('原址改建中', '後庄一號橋', '11'), '')

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'list.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '15.二崙'
            ws.append(['序號', '二代系統ID', '橋梁名稱', '跨數', '其他檢測特殊情形\nex:水深無法檢測..', '系統填寫完成', '系統檢測完成日期'])
            ws.append([1, '101', '仁愛橋-647', 1, '資料標示已拆除', None, None])
            ws.append([2, '102', '引西圳橋', 1, '原橋改建', None, None])
            ws.append([3, '103', '雲44跨越橋', 1, '重複建檔', None, None])
            ws.append([4, '104', '大義橋', 2, '待移交', None, None])
            ws.append([5, '105', '二崙N32', 10, '標示已損毀', None, None])
            ws.append([6, '106', '刪除線未寫備註橋', 1, '', None, None])
            ws['C7'].font = Font(name='標楷體', size=10, strike=True)
            ws.append([7, '107', '後庄一號橋', 1, '原址改建中', '2026-12-07', '2026-12-07'])
            ws.append([8, '108', '正常待檢橋', 2, '', None, None])
            wb.save(p)

            loaded = load_list_bridges(local_path=p)
            by_name = {b['name']: b for b in loaded['bridges']}
            for nm, exp_reason in (
                ('仁愛橋-647', '已拆除'),
                ('引西圳橋', '原橋改建'),
                ('雲44跨越橋', '重複建檔'),
                ('大義橋', '待移交'),
                ('二崙N32', '已損毀'),
                ('刪除線未寫備註橋', '刪除線異動'),
            ):
                self.assertTrue(by_name[nm]['exempt'], f'{nm} 應判為免檢')
                self.assertEqual(by_name[nm]['exempt_reason'], exp_reason)
            self.assertFalse(by_name['後庄一號橋']['exempt'])
            self.assertTrue(by_name['後庄一號橋']['done'])
            self.assertFalse(by_name['正常待檢橋']['exempt'])

            metrics = compute_dashboard_metrics(loaded['bridges'])
            self.assertEqual(metrics.total, 8)
            self.assertEqual(metrics.exempt, 6)
            self.assertEqual(metrics.active_total, 2)
            self.assertEqual(metrics.filled_bridges, 1)
            self.assertEqual(metrics.inspected_bridges, 1)

    def test_cloud_export_preserves_strikethrough_and_fills_across_blank_rows(self):
        from openpyxl import load_workbook
        from bridgefill.core.google_sync import build_xlsx_from_cloud
        from bridgefill.core.scheduler import load_list_bridges

        cloud_data = {
            'sheets': [{
                'name': '15.二崙',
                'headers': ['序號', '二代系統ID', '橋梁名稱', '跨數', '其他檢測特殊情形\nex:水深無法檢測..', '系統填寫完成'],
                'rows': [
                    ['1', '201', '正常橋', '2', '', '2026-12-01'],
                    ['', '', '', '', '', ''],  # 中間夾雜空白列，確認不造成底色與刪除線位移
                    ['2', '202', '二崙N32', '10', '標示已損毀', ''],
                    ['3', '203', '僅加刪除線異動橋', '1', '', ''],
                ],
                'fills': [
                    ['#ffffff', '#ffffff', '#ffff00', '#ffffff', '#ffffff', '#ffffff'],
                    ['#ffffff'] * 6,
                    ['#f4cccc'] * 6,
                    ['#f4cccc'] * 6,
                ],
                'notes': [[''] * 6 for _ in range(4)],
                'strikes': [
                    [0, 0, 0, 0, 0, 0],
                    [0, 0, 0, 0, 0, 0],
                    [1, 1, 1, 1, 1, 1],
                    ['line-through'] * 6,
                ],
            }],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'exported.xlsx'
            build_xlsx_from_cloud(cloud_data, out, year=115)
            wb = load_workbook(out)
            ws = wb['15.二崙']
            # 標準 38 欄：D 欄為橋梁名稱
            self.assertEqual(ws['D2'].value, '正常橋')
            self.assertFalse(bool(ws['D2'].font.strike))
            self.assertEqual(ws['D2'].fill.fgColor.rgb, 'FFFFFF00')

            self.assertEqual(ws['D3'].value, '二崙N32')
            self.assertTrue(bool(ws['D3'].font.strike))
            self.assertTrue(bool(ws['A3'].font.strike))
            self.assertEqual(ws['D3'].fill.fgColor.rgb, 'FFF4CCCC')

            self.assertEqual(ws['D4'].value, '僅加刪除線異動橋')
            self.assertTrue(bool(ws['D4'].font.strike))
            self.assertEqual(ws['D4'].fill.fgColor.rgb, 'FFF4CCCC')
            wb.close()

            # 匯出後的 Excel 重新載入，兩座刪除線橋都應自動辨識為免檢
            reloaded = load_list_bridges(local_path=out)
            by_name = {b['name']: b for b in reloaded['bridges']}
            self.assertFalse(by_name['正常橋']['exempt'])
            self.assertTrue(by_name['二崙N32']['exempt'])
            self.assertEqual(by_name['二崙N32']['exempt_reason'], '已損毀')
            self.assertTrue(by_name['僅加刪除線異動橋']['exempt'])
            self.assertEqual(by_name['僅加刪除線異動橋']['exempt_reason'], '刪除線異動')

    def test_code_gs_v661_sync_keywords_and_font_lines(self):
        from bridgefill.core import google_sync as gs
        code_gs = (Path(__file__).resolve().parent.parent / 'templates' / 'scripts' / 'Code.gs').read_text(encoding='utf-8')
        self.assertIn(f"const SCRIPT_VERSION = '{gs.SCRIPT_VERSION}';", code_gs)
        for kw in ('已拆除', '已改建', '原橋改建', '重複建檔', '待移交', '已移交', '已損毀'):
            self.assertIn(kw, code_gs)
        self.assertIn('getFontLines()', code_gs)
        self.assertIn('strikes:', code_gs)
