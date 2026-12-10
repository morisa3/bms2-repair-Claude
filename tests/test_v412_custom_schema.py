"""v4.12.000.0 測試：縣市自訂總表產生器、橋名牌字串組合、照片單寫防重複、Code.gs 上色與 LITE_JS 列表保護。"""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from bridgefill.core import bridge_list as bl
from bridgefill.core.custom_schema import (
    SheetSchema, format_bridge_plate, generate_custom_bridge_list, parse_bridge_plate, schema_columns,
)


class CustomSchemaAndV412FixesTest(unittest.TestCase):
    def test_bridge_plate_format_and_parse(self):
        self.assertEqual(format_bridge_plate('良好', False, False), '良好')
        self.assertEqual(format_bridge_plate('損壞', True, False), '損壞、內容錯誤')
        self.assertEqual(format_bridge_plate('損壞', True, True), '損壞、內容錯誤（擺放位置顛倒）')
        self.assertEqual(format_bridge_plate('良好', True, True), '內容錯誤（擺放位置顛倒）')
        self.assertEqual(parse_bridge_plate('損壞、內容錯誤（擺放位置顛倒）'), ('損壞', True, True))
        self.assertEqual(parse_bridge_plate('遺失'), ('遺失', False, False))

    def test_custom_schema_excludes_u1_by_default_and_generates_excel(self):
        sc = SheetSchema(name='雲林縣', year=116, include_u1=False, include_photos=False)
        cols = [h for h, _ in schema_columns(sc)]
        self.assertFalse(any('U=1' in h for h in cols))
        self.assertTrue(any('116年新增劣化' in h for h in cols))
        self.assertFalse(any('六張基本照片' in h for h in cols))
        self.assertTrue(any('橋名牌' in h for h in cols))

        sc_u1 = SheetSchema(name='雲林縣含U1', year=116, include_u1=True, include_photos=True)
        cols_u1 = [h for h, _ in schema_columns(sc_u1)]
        self.assertTrue(any('前期觀測劣化\n(U=1)' == h for h in cols_u1))
        self.assertTrue(any('116年新增劣化\n(U=1)' == h for h in cols_u1))
        self.assertTrue(any('六張基本照片' in h for h in cols_u1))

        with tempfile.TemporaryDirectory() as td:
            out = generate_custom_bridge_list(sc, Path(td) / 'sheet' / '雲林縣-116年橋梁總表.xlsx', sheet_names=('西螺', '莿桐'))
            self.assertTrue(out.is_file())
            wb = load_workbook(out)
            self.assertIn('西螺', wb.sheetnames)
            self.assertIn('莿桐', wb.sheetnames)
            self.assertIn('說明', wb.sheetnames)

    def test_write_photos_only_skips_when_already_yes_and_extra_fields_written(self):
        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / '總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '西螺'
            ws.append([
                '序號', '二代系統ID', '橋梁名稱', '下橋路徑(ABCD)', '輔助設備(A/B)',
                '六張基本照片拍攝(是/否)', '橋名牌損壞、遺失或內容錯誤', '其他檢測特殊情形\nex:水深無法檢測..',
            ])
            ws.append([1, 22571, '西螺N33', '', '', '否', '', ''])
            wb.save(xlsx)

            changed1, _ = bl.write_photos_only(xlsx, '22571', '', '西螺N33')
            self.assertTrue(changed1)
            changed2, msg2 = bl.write_photos_only(xlsx, '22571', '', '西螺N33')
            self.assertFalse(changed2)
            self.assertIn('已為「是」', msg2)

            bl.write_access_only(xlsx, '22571', '', '西螺N33', 'C\n徒步下橋', '', extra_fields={
                '橋名牌損壞、遺失或內容錯誤': '損壞、內容錯誤（擺放位置顛倒）',
                '其他檢測特殊情形\nex:水深無法檢測..': '水深無法檢測',
            })
            wb2 = load_workbook(xlsx)
            self.assertEqual(wb2['西螺']['F2'].value, '是')
            self.assertEqual(wb2['西螺']['G2'].value, '損壞、內容錯誤（擺放位置顛倒）')
            self.assertEqual(wb2['西螺']['H2'].value, '水深無法檢測')

    def test_code_gs_removes_serial_green_and_adds_two_stage_bridge_color(self):
        gs_src = (Path(__file__).resolve().parent.parent / 'templates' / 'scripts' / 'Code.gs').read_text(encoding='utf-8')
        self.assertNotIn('COLOR_SERIAL', gs_src)
        self.assertIn("const COLOR_PATH = '#ffff00'", gs_src)
        self.assertIn("const COLOR_DONE = '#b7e1cd'", gs_src)
        self.assertIn("if (name === 'photos' && cur === '是') continue;", gs_src)


if __name__ == '__main__':
    unittest.main()
