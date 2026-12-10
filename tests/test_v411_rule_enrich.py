"""v4.11.000.0 測試：未命中規則劣化之相近規則推薦與既有規則關鍵字補充。"""
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from bridgefill.core.editing import load_rules_checked, rules_file
from bridgefill.core.rule_add import append_rule_keyword, similar_existing_rules


class RuleEnrichAndSimilarTest(unittest.TestCase):
    def test_similar_existing_rules_ranks_same_method_first(self):
        rules, err = load_rules_checked(rules_file())
        self.assertEqual(err, '')
        candidate = {
            'component': '引道路堤',
            '劣化類型': '路堤損傷',
            '劣化樣態': 'AC局部粒料剝離起砂',
            '維修工法': '舖設瀝青混凝土舖面，粗粒料9.5mm，針入度60-70',
            '維修單位': '平方公尺',
            '單價': '350',
        }
        sims = similar_existing_rules(candidate, rules, limit=5)
        self.assertTrue(sims)
        top = sims[0]
        self.assertEqual(top['rule_id'], '1-01')
        self.assertIn('維修工法一致', top['reasons'])
        self.assertGreaterEqual(top['score'], 80)

    def test_append_rule_keyword_updates_excel_deduplicates_and_reloads(self):
        src_v3 = Path(__file__).resolve().parent.parent / 'templates' / 'rules' / '劣化說明與維修單價v3.xlsx'
        with tempfile.TemporaryDirectory() as td:
            copy_v3 = Path(td) / 'v3_copy.xlsx'
            shutil.copy2(src_v3, copy_v3)
            rid, ws_title, updated_kw, changed, snap = append_rule_keyword(
                copy_v3, '1-01', 'AC局部起砂', sheet_hint='引道路堤', note='測試橋補充', backup_dir=Path(td) / 'bak',
            )
            self.assertEqual((rid, ws_title, changed), ('1-01', '引道路堤', True))
            self.assertIn('AC局部起砂', updated_kw)

            # 再次補充相同關鍵字應自動去重不重複寫入
            _, _, _, changed2, _ = append_rule_keyword(
                copy_v3, '1-01', 'AC局部起砂', sheet_hint='引道路堤', backup_dir=Path(td) / 'bak',
            )
            self.assertFalse(changed2)

            # 確認 Excel 說明欄已註記且規則表可重新正常讀取
            wb = load_workbook(copy_v3)
            ws = wb['引道路堤']
            headers = [str(c.value or '').strip() for c in ws[1]]
            id_c, kw_c, note_c = headers.index('劣化ID') + 1, headers.index('任一關鍵字') + 1, headers.index('說明') + 1
            for r in range(2, ws.max_row + 1):
                if str(ws.cell(r, id_c).value or '').strip() == '1-01':
                    self.assertIn('AC局部起砂', str(ws.cell(r, kw_c).value or ''))
                    self.assertIn('補充關鍵字「AC局部起砂」', str(ws.cell(r, note_c).value or ''))
                    break
            reloaded, err = load_rules_checked(copy_v3)
            self.assertEqual(err, '')
            self.assertGreater(len(reloaded), 400)


if __name__ == '__main__':
    unittest.main()
