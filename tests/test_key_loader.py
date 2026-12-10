"""user_data\\keys\\ 自動讀取並匹配 Google 試算表與規則管理表 JSON 金鑰測試。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from bridgefill.core.google_sync import PROFILE_TYPE, write_profiles
from bridgefill.core.key_loader import RULES_CLOUD_TYPE, load_keys_from_folder, parse_key_payload
from bridgefill.core.local_files import ensure_directories
from bridgefill.ui import credentials


class KeyLoaderTests(unittest.TestCase):
    def test_ensure_directories_creates_keys_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            ensure_directories(tmp)
            self.assertTrue((Path(tmp) / 'user_data' / 'keys').is_dir())

    def test_autoload_matches_google_and_rules_regardless_of_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys_dir = Path(tmp) / 'keys'
            keys_dir.mkdir()
            write_profiles(keys_dir / '任意檔名A.json', {
                '115年北雲林自檢橋梁總表': {
                    'url': 'https://script.google.com/macros/s/north/exec',
                    'token': 'tok-north',
                    'sheet_url': 'https://docs.google.com/spreadsheets/d/north',
                },
            })
            write_profiles(keys_dir / '任意檔名B.json', {
                '115年南雲林自檢橋梁總表': {
                    'url': 'https://script.google.com/macros/s/south/exec',
                    'token': 'tok-south',
                },
            })
            (keys_dir / '任意規則設定.json').write_text(json.dumps({
                'type': RULES_CLOUD_TYPE,
                'url': 'https://script.google.com/macros/s/rules/exec',
                'token': 'tok-rules',
                'auto': True,
                'sheet_url': 'https://docs.google.com/spreadsheets/d/rules',
            }, ensure_ascii=False), encoding='utf-8-sig')

            updated, res = load_keys_from_folder(keys_dir, {})
            self.assertTrue(res.changed)
            self.assertEqual(set(res.google_added), {'115年北雲林自檢橋梁總表', '115年南雲林自檢橋梁總表'})
            self.assertTrue(res.rules_updated)
            self.assertEqual(updated['list_mode'], 'google')
            self.assertIn(updated['google_active'], updated['google_profiles'])
            self.assertEqual(updated['google_profiles']['115年北雲林自檢橋梁總表']['token'], 'tok-north')
            self.assertEqual(updated['google_profiles']['115年南雲林自檢橋梁總表']['token'], 'tok-south')
            self.assertEqual(updated['rules_cloud']['token'], 'tok-rules')
            self.assertIn('新增 Google 總表 2 組', res.summary())
            self.assertIn('載入 Google 規則管理表連線', res.summary())

    def test_unchanged_file_preserves_manual_edits_but_updated_file_applies(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys_dir = Path(tmp) / 'keys'
            keys_dir.mkdir()
            p = keys_dir / 'team.json'
            write_profiles(p, {
                '總表A': {'url': 'https://script.google.com/macros/s/v1/exec', 'token': 'tok-v1'},
            })
            s1, r1 = load_keys_from_folder(keys_dir, {})
            self.assertTrue(r1.changed)

            # 使用者在介面上手動修改網址與金鑰；舊 JSON 檔未變動 → 下次重開不應蓋掉手動調整
            s1['google_profiles']['總表A']['url'] = 'https://script.google.com/macros/s/manual/exec'
            s1['google_profiles']['總表A']['token'] = 'tok-manual'
            s2, r2 = load_keys_from_folder(keys_dir, s1)
            self.assertFalse(r2.changed)
            self.assertEqual(s2['google_profiles']['總表A']['url'], 'https://script.google.com/macros/s/manual/exec')

            # force=True（手動按重新掃描）→ 依資料夾檔案套用
            s_force, r_force = load_keys_from_folder(keys_dir, s1, force=True)
            self.assertTrue(r_force.changed)
            self.assertEqual(s_force['google_profiles']['總表A']['url'], 'https://script.google.com/macros/s/v1/exec')

            # 更新 JSON 檔案內容與 mtime → 下次啟動自動套用新金鑰
            write_profiles(p, {
                '總表A': {'url': 'https://script.google.com/macros/s/v2/exec', 'token': 'tok-v2-longer'},
            })
            st = p.stat()
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            s3, r3 = load_keys_from_folder(keys_dir, s1)
            self.assertTrue(r3.changed)
            self.assertEqual(r3.google_updated, ['總表A'])
            self.assertEqual(s3['google_profiles']['總表A']['token'], 'tok-v2-longer')

    def test_restores_missing_vault_tokens_on_new_computer(self):
        """模擬免安裝資料夾複製到新電腦：layout.json 有 token_in_vault=True 但新電腦認證管理員是空的。"""
        with tempfile.TemporaryDirectory() as tmp:
            keys_dir = Path(tmp) / 'keys'
            keys_dir.mkdir()
            write_profiles(keys_dir / 'sheets.json', {
                '北雲林': {'url': 'https://script.google.com/macros/s/n/exec', 'token': 'secret-n'},
            })
            (keys_dir / 'rules.json').write_text(json.dumps({
                'type': RULES_CLOUD_TYPE,
                'url': 'https://script.google.com/macros/s/r/exec',
                'token': 'secret-r',
                'auto': True,
            }), encoding='utf-8')

            old_vault = credentials.vault()
            try:
                # 電腦 A 匯入後把金鑰存進 Vault A，產生不含明文金鑰的 layout.json
                vault_a = credentials.MemoryVault()
                credentials.use(vault_a)
                s_a, _ = load_keys_from_folder(keys_dir, {})
                saved_layout = credentials.stash_tokens(s_a)
                self.assertTrue(saved_layout['google_profiles']['北雲林']['token_in_vault'])
                self.assertEqual(saved_layout['google_profiles']['北雲林']['token'], '')

                # 複製到電腦 B（空白 Vault B）：restore_tokens 補不到金鑰，但 load_keys_from_folder 自動補齊！
                vault_b = credentials.MemoryVault()
                credentials.use(vault_b)
                self.assertEqual(
                    set(credentials.find_missing_vault_tokens(saved_layout)),
                    {'Google 試算表「北雲林」', 'Google 規則管理表'},
                )
                restored_b = credentials.restore_tokens(json.loads(json.dumps(saved_layout)))
                fixed_b, res_b = load_keys_from_folder(keys_dir, restored_b)
                self.assertTrue(res_b.changed)
                self.assertEqual(res_b.google_tokens_restored, ['北雲林'])
                self.assertTrue(res_b.rules_token_restored)
                self.assertEqual(fixed_b['google_profiles']['北雲林']['token'], 'secret-n')
                self.assertEqual(fixed_b['rules_cloud']['token'], 'secret-r')

                # 寫回後，電腦 B 的認證管理員已補齊，不再回報缺金鑰
                layout_b = credentials.stash_tokens(fixed_b)
                self.assertEqual(credentials.find_missing_vault_tokens(layout_b), [])
            finally:
                credentials.use(old_vault)

    def test_respects_existing_local_excel_mode_and_handles_bad_and_bundle_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys_dir = Path(tmp) / 'keys'
            keys_dir.mkdir()
            (keys_dir / 'broken.json').write_text('{not valid json', encoding='utf-8')
            (keys_dir / 'random.json').write_text(json.dumps({'hello': 'world'}), encoding='utf-8')
            (keys_dir / 'bundle.json').write_text(json.dumps({
                'google_profiles': {
                    '專案總表': {'url': 'https://script.google.com/macros/s/b/exec', 'token': 'tok-b'},
                },
                'rules_cloud': {
                    'url': 'https://script.google.com/macros/s/rb/exec', 'token': 'tok-rb', 'auto': False,
                },
            }, ensure_ascii=False), encoding='utf-8')

            initial = {'list_mode': 'local', 'list_path': r'C:\temp\local.xlsx'}
            updated, res = load_keys_from_folder(keys_dir, initial)
            self.assertEqual(updated['list_mode'], 'local')          # 不強行切換既有的本機 Excel 模式
            self.assertEqual(res.google_added, ['專案總表'])
            self.assertTrue(res.rules_updated)
            self.assertFalse(updated['rules_cloud']['auto'])
            self.assertEqual(res.ignored, ['random.json'])
            self.assertEqual(len(res.warnings), 1)
            self.assertIn('broken.json', res.warnings[0])

    def test_fallback_without_type_field(self):
        profs, rc = parse_key_payload(
            {'url': 'https://script.google.com/macros/s/x/exec', 'token': 't1', 'auto': True},
            filename='my_rules.json',
        )
        self.assertEqual(profs, {})
        self.assertEqual(rc['token'], 't1')

        profs2, rc2 = parse_key_payload(
            {'type': PROFILE_TYPE, 'profiles': {'甲': {'url': 'https://script.google.com/macros/s/y/exec', 'token': 't2'}}},
            filename='any.json',
        )
        self.assertEqual(profs2['甲']['token'], 't2')
        self.assertIsNone(rc2)


if __name__ == '__main__':
    unittest.main()
