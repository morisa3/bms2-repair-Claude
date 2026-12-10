"""v4.9.000.0 測試：規則表直接新增、Google 試算表新規則雲端同步、制式範本 Excel 產生器。"""
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from bridgefill.core.rule_add import add_rules
from bridgefill.core.rule_cloud import (
    EXPAND_SHEET, GUIDE_SHEET, TEMPLATE_HEADERS, TEMPLATE_SHEET, RulesCloudClient, build_cloud_rule_row,
    generate_rules_cloud_template,
)


class RulesCloudAndDirectAddTest(unittest.TestCase):
    def test_generate_rules_cloud_template_and_cloud_row_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / '橋梁劣化新規則管理表範本.xlsx'
            generate_rules_cloud_template(out)
            self.assertTrue(out.is_file())
            wb = load_workbook(out)
            self.assertEqual(wb.sheetnames, [TEMPLATE_SHEET, EXPAND_SHEET, GUIDE_SHEET])
            headers = [c.value for c in wb[TEMPLATE_SHEET][1]]
            self.assertEqual(tuple(headers), TEMPLATE_HEADERS)
            self.assertGreaterEqual(wb[TEMPLATE_SHEET].max_row, 3)  # 表頭 + 2 條範例列

        row = build_cloud_rule_row('13-99', '主梁或橫隔梁或橋面版', {
            'component': '主梁',
            '劣化類型': '混凝土剝落',
            '劣化樣態': '局部剝落',
            '維修工法': '混凝土修復',
            '維修單位': '平方公尺',
            '單價': 4500,
            '處理方式': '自動',
            '備註範本': '{位置} {樣態}。(m*m)*1',
            '說明': '測試新增',
        }, source_label='程式手動新增')
        self.assertEqual(row['狀態'], '待審核')
        self.assertEqual(row['劣化ID'], '13-99')
        self.assertEqual(row['平方公尺單價'], '4500')
        self.assertEqual(row['處單價'], '')
        self.assertEqual(row['任一關鍵字'], '局部剝落')

    def test_manual_add_rule_writes_to_v3_workbook_and_syncs_cloud_payload(self):
        src_v3 = Path(__file__).resolve().parent.parent / 'templates' / 'rules' / '劣化說明與維修單價v3.xlsx'
        with tempfile.TemporaryDirectory() as td:
            copy_v3 = Path(td) / 'v3_copy.xlsx'
            shutil.copy2(src_v3, copy_v3)
            added = add_rules(copy_v3, [{
                'component': '引道路堤',
                '劣化類型': '路堤損傷',
                '劣化樣態': 'AC局部網裂測試',
                '維修工法': '鋪設瀝青混凝土鋪面',
                '維修單位': '平方公尺',
                '單價': 380,
                '處理方式': '自動',
                '任一關鍵字': 'AC局部網裂測試',
                '備註範本': '{位置} {樣態}。(m*m)*1',
                '說明': '單元測試驗證',
                'kind': '手動新增',
                'source': '程式手動新增',
            }], backup_dir=Path(td) / 'bak')
            self.assertEqual(len(added), 1)
            rid, ws_title, rule = added[0]
            self.assertEqual(ws_title, '引道路堤')
            self.assertTrue(rid.startswith('1-'))

            wb = load_workbook(copy_v3)
            ws = wb['引道路堤']
            headers = [str(c.value or '').strip() for c in ws[1]]
            last_row = [ws.cell(ws.max_row, c).value for c in range(1, len(headers) + 1)]
            row_dict = dict(zip(headers, last_row))
            self.assertEqual(row_dict['劣化ID'], rid)
            self.assertEqual(row_dict['劣化樣態'], 'AC局部網裂測試')
            self.assertEqual(row_dict['平方公尺單價'], 380)
            self.assertIn('程式手動新增', str(row_dict['說明']))

            captured = {}
            client = RulesCloudClient('https://script.google.com/macros/s/test/exec', 'secret')
            client._call = lambda p: (captured.update(p) or {'ok': True, 'added': 1, 'skipped': 0})
            cloud_row = build_cloud_rule_row(rid, ws_title, rule)
            res = client.append_rules([cloud_row])
            self.assertEqual(res['added'], 1)
            self.assertEqual(captured['action'], 'append_rules')
            self.assertEqual(captured['rows'][0]['劣化樣態'], 'AC局部網裂測試')
            self.assertEqual(captured['rows'][0]['平方公尺單價'], '380')


if __name__ == '__main__':
    unittest.main()
