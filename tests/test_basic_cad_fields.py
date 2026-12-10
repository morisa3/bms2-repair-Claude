"""6.9：基本資料 json 多存基本資料頁全部欄位（site_fields）與 CAD 腳本用摘要（cad）。只解析已讀的頁面，不多開網頁。"""
import unittest
from pathlib import Path

from bridgefill.site.pages import parse_basic_data

PAGE = Path(__file__).resolve().parents[1] / 'fixtures' / 'private' / 'pages' / '編輯橋梁基本資料頁.html'


@unittest.skipUnless(PAGE.is_file(), '需要 fixtures/private 的基本資料頁')
class BasicCadFieldsTests(unittest.TestCase):
    def test_cad_summary(self):
        values = parse_basic_data(PAGE.read_text(encoding='utf-8')).values
        cad = values['cad']
        self.assertEqual((cad['系統ID'], cad['橋梁名稱'], cad['鄉鎮'], cad['轄下機關']), ('15952', '龍門大橋', '竹山', '南投縣政府'))
        self.assertEqual((cad['主梁型式'], cad['結構型式'], cad['竣工年月'], cad['竣工/橋齡']),
                         ('箱型梁', '梁式橋', '89年4月', f"89/{cad['橋齡']}"))
        self.assertEqual((cad['橋頭GPS經度'], cad['橋頭GPS緯度']), ('120.65985', '23.67387'))
        self.assertEqual(cad['參考地標'], '鯉魚高幹262(投53線8K+000)')
        self.assertEqual(cad['腐蝕等級(碳鋼)'], '暫無資料')
        self.assertEqual(cad['跨距分配'], '25+1@42.5+2@40+4@40+4@40+30')

    def test_site_fields_use_selected_values_only(self):
        fields = parse_basic_data(PAGE.read_text(encoding='utf-8')).values['site_fields']
        self.assertIn('電力', fields['附掛管線'])                         # 勾選的才算（網站載入時以 setCheckbox 勾選）
        self.assertNotIn('瓦斯', fields['附掛管線'])
        self.assertNotIn('第一類', fields.get('停用類型', ''))            # 沒勾選的選項不當值
        self.assertEqual(fields['橋頭里程'], '7K+682M')
        self.assertFalse(any(k.startswith('up_') for k in fields))


if __name__ == '__main__':
    unittest.main()
