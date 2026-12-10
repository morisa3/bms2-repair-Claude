"""v5.10 UI 改版測試：⑤ 條件同步按鈕與自動隱藏標籤、⑥ 寫入總表設定與工作溫度計進度表、本機 Excel 進度計算。"""
import os
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import PatternFill

from bridgefill.ui.ui_constants import STEPS


class V510RedesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_step5_and_autohide_label(self):
        from bridgefill.ui.photo_export_mixin import _AutoHideLabel
        # v6.0 將原 ⑥ 移至頂部第 3 段滑軌「工作進度溫度計」，日常填報分頁收斂為 ①～⑤ 步
        self.assertEqual(len(STEPS), 5)
        self.assertEqual(STEPS[4], '⑤ 下橋路徑／匯出')
        lbl = _AutoHideLabel('')
        self.assertTrue(lbl.isHidden())
        lbl.setText('✓ 已寫入')
        self.assertFalse(lbl.isHidden())
        lbl.setText('   ')
        self.assertTrue(lbl.isHidden())
        lbl.deleteLater()

    def test_local_excel_stats_and_thermometer_rendering(self):
        from bridgefill.ui.bridge_list_mixin import BridgeListMixin

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '115年度總表.xlsx'
            wb = Workbook()
            ws1 = wb.active
            ws1.title = '13.莿桐'
            ws1.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '下橋路徑(ABCD)', '系統填寫完成'])
            ws1.append([1, 22455, 'YL01', '福德橋', 'D', '2026-06-01'])        # 程式完成 + 下橋路徑
            ws1.append([2, 22891, 'YL02', '東新橋', 'C', None])                # 同事手填（綠底）+ 下橋路徑
            ws1.cell(3, 4).fill = PatternFill('solid', fgColor='FFB7E1CD')
            ws1.append([3, 22901, 'YL03', '莿桐N25', None, None])              # 未完成
            ws1.append(['解除管養', 22902, 'YL04', '舊橋(已拆除)', None, None])  # 免檢
            ws2 = wb.create_sheet('14.西螺')
            ws2.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '下橋路徑(ABCD)', '系統填寫完成'])
            ws2.append([1, 23001, 'YL05', '西螺N1', 'D', '2026-06-02'])
            wb.save(p)

            dummy = type('_Host', (BridgeListMixin,), {})()
            dummy.buttons = {}
            dummy.busy = False
            dummy.pairs = []
            dummy.current_header = {}
            dummy.list_is_google = lambda: False
            dummy.list_path = lambda: p
            dummy.google_client = lambda: None
            dummy.google_profiles = lambda: {}
            dummy.google_active = lambda: ''
            dummy.remember_setting = lambda *a: None
            dummy.list_status_counts = lambda: (5, 5, 2)
            dummy.pick_list_file = lambda: None
            dummy.open_bridge_list_target = lambda: None
            dummy.google_settings_dialog = lambda: None
            dummy.export_cloud_xlsx = lambda: None
            dummy.use_google_profile = lambda *a: None
            dummy._on_list_batch_action_clicked = lambda: None
            dummy.schedule_dir = Path(tmp) / 'schedule'

            stats = dummy._compute_local_excel_stats(p)
            self.assertEqual(stats['total'], 5)
            self.assertEqual(stats['exempt'], 1)
            self.assertEqual(stats['active_total'], 4)
            self.assertEqual(stats['done'], 3)
            self.assertEqual(stats['done_program'], 2)
            self.assertEqual(stats['done_manual'], 1)
            self.assertEqual(stats['with_path'], 3)
            self.assertEqual(len(stats['by_sheet']), 2)

            tab = dummy.build_list_tab()
            dummy.render_progress_thermometer(stats, source_label='115年度總表')
            self.assertEqual(dummy.progress_dashboard.kpi_fill_big.text(), '75.0%')
            self.assertEqual(dummy.thermo_table.rowCount(), 3)  # 2 鄉鎮 + 1 全案合計列
            self.assertFalse(dummy.thermo_table.isHidden())
            self.assertTrue(dummy.progress_dashboard.town_empty_lbl.isHidden())
            self.assertIn('3 / 4 座', dummy.progress_dashboard.kpi_fill_sub.text())
            tab.deleteLater()

    def test_conditional_manual_sync_button(self):
        from PySide6.QtWidgets import QCheckBox, QPushButton
        from bridgefill.ui.bridge_list_mixin import BridgeListMixin

        dummy = type('_Host', (BridgeListMixin,), {})()
        btn = QPushButton('輸出到總表')
        cb = QCheckBox('同步輸出到總表')
        dummy.buttons = {'list_sync': btn}
        dummy.list_auto = cb
        dummy.busy = False
        dummy.pairs = [object()]
        dummy.current_header = {'橋梁名稱': '東新橋'}
        dummy.list_is_google = lambda: True
        dummy.google_client = lambda: object()
        dummy.google_active = lambda: '115北雲林'
        dummy.list_path = lambda: None

        # 勾選同步輸出到總表 → 輸出到總表停用
        cb.setChecked(True)
        dummy._update_manual_sync_button()
        self.assertFalse(btn.isEnabled())

        # 取消勾選 → 輸出到總表啟用
        cb.setChecked(False)
        dummy._update_manual_sync_button()
        self.assertTrue(btn.isEnabled())
        btn.deleteLater()
        cb.deleteLater()


if __name__ == '__main__':
    unittest.main()
