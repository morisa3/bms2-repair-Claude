"""v5.2.000.0 P0～P2 全面強化測試：
- P0-1：Google 試算表 current_only 遇到本期已維修前期缺失自動更新前期觀測劣化＋追加過去維修紀錄、新增橋空白補填
- P0-2：Word COM 關閉警示對話框、批次共用單一 Word 轉 PDF、前期資料純黑白 Excel (.xlsx) 輸出
- P0-3：Windows 認證管理員換電腦遺失金鑰偵測、連線設定匯出／匯入保留 sheet_url
- P0-4：鄉鎮資料夾去分裂（莿桐 → 既有 13.莿桐）
- P1-5 / P1-8：Code.gs 單列批次寫入（保公式）與 Google 雲端全案進度統計（含舊版退回）
- P1-6：BMS2 Session 逾時（重導向登入頁）偵測與 SessionExpiredError
- P1-7：now-output\\*-完成.json 掃描、讀取與離線重建 bridge_list.Sources
- P2-9 / P2-10：原子寫入 JSON 與輸出／同步前品質快檢（U≧3 無工法／單價 0、年度不符、淨高異常）
"""
import http.server
import inspect
import json
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

from bridgefill.core import bridge_list as bl
from bridgefill.core.google_sync import (
    SCRIPT_VERSION, GoogleSheetClient, build_sync_payload, read_profiles, write_profiles,
)
from bridgefill.core.list_fields import audit_before_sync
from bridgefill.core.matching import Defect, KIND_NEW, KIND_REPAIRED, Pair
from bridgefill.core.opinion import Entry
from bridgefill.core.prior_sheet import (
    build_prior_plan, export_prior_pdfs, export_prior_xlsx,
)
from bridgefill.core import prior_sheet_docx
from bridgefill.core.storage import (
    NOW_OUTPUT_FOLDER, atomic_write_json, discover_completed_outputs,
    match_existing_township_folder, read_completed_output, sources_from_completed,
    write_completed_output,
)
from bridgefill.ui import credentials
from bridgefill.ui.fetcher import FetchError, SessionExpiredError, is_login_redirect


class P0GoogleSyncRepairsTests(unittest.TestCase):
    def test_current_only_without_repairs_skips_prior_but_provides_prior_if_blank(self):
        sources = bl.Sources(
            inventory_id='37996',
            header={'橋梁編號': '14-004', '橋梁名稱': '行度橋', '檢測日期': '2026-11-29'},
            basic={'spans': '1'},
            prior_items=[(Entry('1', '橋台', {'remark': 'A1 混凝土蜂窩', 'u': '2'}, 2, 2, 2), 113)],
            new_items=[],
            repaired_now=[],
            current_only=True,
        )
        payload = build_sync_payload(sources)
        self.assertNotIn('prior1', payload['values'])
        self.assertNotIn('prior2', payload['values'])
        self.assertNotIn('repairs', payload['values'])
        self.assertEqual(payload['force_update'], [])
        self.assertEqual(payload['append_repairs'], [])
        self.assertIn('prior2', payload['prior_if_blank'])
        self.assertIn('蜂窩', payload['prior_if_blank']['prior2'])

    def test_current_only_with_repaired_prior_updates_prior_and_appends_repairs(self):
        sources = bl.Sources(
            inventory_id='37996',
            header={'橋梁編號': '14-004', '橋梁名稱': '行度橋', '檢測日期': '2026-11-29'},
            basic={'spans': '1'},
            prior_items=[],   # 原本唯一的 U=2 缺失今年已維修，所以仍存在的前期缺失變成空
            new_items=[],
            repaired_now=[(115, '橋台A1混凝土蜂窩（115年已維修）')],
            current_only=True,
        )
        payload = build_sync_payload(sources)
        self.assertEqual(payload['values']['prior1'], '無')
        self.assertEqual(payload['values']['prior2'], '無')
        self.assertEqual(payload['values']['prior3'], '無')
        self.assertEqual(payload['force_update'], ['prior1', 'prior2', 'prior3'])
        self.assertTrue(payload['append_repairs'])
        self.assertIn('115年已維修', payload['append_repairs'][0])
        self.assertTrue(any('已維修' in n for n in payload['notes']))

    def test_apps_scripts_version_and_batch_write_features(self):
        from bridgefill.core.google_sync import RULES_SCRIPT_VERSION
        root = Path(__file__).resolve().parents[1]
        code_gs = (root / 'templates' / 'scripts' / 'Code.gs').read_text(encoding='utf-8')
        rules_gs = (root / 'templates' / 'scripts' / 'RulesCode.gs').read_text(encoding='utf-8')
        self.assertIn(f"SCRIPT_VERSION = '{SCRIPT_VERSION}'", code_gs)
        self.assertIn(f"SCRIPT_VERSION = '{RULES_SCRIPT_VERSION}'", rules_gs)
        for marker in ('getFormulas()', 'rowRange.setValues', 'force_update', 'append_repairs', 'prior_if_blank', 'handleStats'):
            self.assertIn(marker, code_gs)

    def test_legacy_layout_auto_migration_is_safe_and_idempotent(self):
        from bridgefill.core.local_files import ensure_directories, migrate_legacy_layout
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'data').mkdir()
            (root / 'data' / '劣化說明與維修單價v3.xlsx').write_text('old-rules', encoding='utf-8')
            (root / 'sheet').mkdir()
            (root / 'sheet' / '總表.xlsx').write_text('sheet', encoding='utf-8')
            (root / 'scan' / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata').mkdir(parents=True)
            (root / 'scan' / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / 'a.json').write_text('{}', encoding='utf-8')
            (root / 'temp' / 'review').mkdir(parents=True)
            (root / 'temp' / 'layout.json').write_text('{"k":1}', encoding='utf-8')
            (root / 'temp' / 'review' / 'r.json').write_text('{}', encoding='utf-8')
            (root / 'temp' / '雲林縣政府' / '13.莿桐' / 'now-brigdedata').mkdir(parents=True)
            (root / 'temp' / '雲林縣政府' / '13.莿桐' / 'now-brigdedata' / 'b.json').write_text('{}', encoding='utf-8')
            (root / '判讀結果').mkdir()
            (root / '判讀結果' / 'rep.xlsx').write_text('rep', encoding='utf-8')
            (root / '前期資料').mkdir()
            (root / '前期資料' / 'p.docx').write_text('doc', encoding='utf-8')
            (root / 'backup').mkdir()
            (root / 'backup' / 'bk.xlsx').write_text('bk', encoding='utf-8')
            # 預先在新位置放一個新檔，驗證合併時絕不覆蓋新檔
            (root / 'templates' / 'rules').mkdir(parents=True)
            (root / 'templates' / 'rules' / '劣化說明與維修單價v3.xlsx').write_text('new-rules', encoding='utf-8')
            (root / 'data' / 'supervisors.json').write_text('{"A":["雲林"]}', encoding='utf-8')

            actions = migrate_legacy_layout(root)
            ensure_directories(root)
            self.assertTrue(actions)
            self.assertEqual((root / 'templates' / 'rules' / '劣化說明與維修單價v3.xlsx').read_text(encoding='utf-8'), 'new-rules')
            self.assertTrue((root / 'templates' / 'rules' / 'supervisors.json').is_file())
            self.assertTrue((root / 'templates' / 'sheets' / '總表.xlsx').is_file())
            self.assertTrue((root / 'workspace' / 'scan' / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / 'a.json').is_file())
            self.assertTrue((root / 'workspace' / 'temp' / '雲林縣政府' / '13.莿桐' / 'now-brigdedata' / 'b.json').is_file())
            self.assertTrue((root / 'user_data' / 'layout.json').is_file())
            self.assertTrue((root / 'user_data' / 'review' / 'r.json').is_file())
            self.assertTrue((root / 'user_data' / 'backup' / 'bk.xlsx').is_file())
            self.assertTrue((root / 'output' / 'reports' / 'rep.xlsx').is_file())
            self.assertTrue((root / 'output' / 'prior_sheets' / 'p.docx').is_file())
            # 再次呼叫應為冪等無錯誤
            self.assertEqual(migrate_legacy_layout(root), [])

    def test_find_unorganized_files_detects_legacy_only(self):
        from bridgefill.core.store_organize import find_unorganized_files
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = root / 'workspace' / 'scan'
            temp_scan = root / 'workspace' / 'temp' / 'scan'
            review = root / 'user_data' / 'review'
            # 已歸類（4 層標準結構）：不應被檢出
            good_prior = store / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / '2024-04-14-莿桐N6-前期.json'
            good_basic = store / '雲林縣政府' / '13.莿桐' / 'pre-brigdeFEdata' / '2024-04-14-莿桐N6-基本資料.json'
            good_prior.parent.mkdir(parents=True)
            good_basic.parent.mkdir(parents=True)
            good_prior.write_text('{}', encoding='utf-8')
            good_basic.write_text('{}', encoding='utf-8')
            self.assertEqual(find_unorganized_files(store, temp_scan, review), [])

            # 未分鄉鎮的舊版 3 層前期檔 + 舊 temp\scan 檔 + 舊審查檔：必須全部檢出（0000-00-00 空白前期除外）
            old_prior = store / '雲林縣政府' / 'pre-brigdedata' / '2024-05-01-舊橋-前期.json'
            old_temp = temp_scan / '2026-11-20-舊橋-檢測.json'
            blank_first = temp_scan / '0000-00-00-新橋-前期.json'
            old_review = review / '2026-11-20-舊橋-審查.json'
            for p in (old_prior, old_temp, blank_first, old_review):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('{}', encoding='utf-8')
            found = find_unorganized_files(store, temp_scan, review)
            self.assertEqual({p.name for p in found}, {old_prior.name, old_temp.name, old_review.name})


class P0PriorPdfXlsxTests(unittest.TestCase):
    def _sample_plan(self, name='龍門橋'):
        scan = {
            'header': {'橋梁名稱': name, '橋梁編號': '13-030', '總橋孔數': '1', '檢測日期': '2024-10-12'},
            'rows': [{
                'component': '橋台', 'columns': {'位置': '橋頭', '編號': 'A001'}, 'deru': '2 2 1 1', 'status': '缺失',
                'defects': [{'deru': '2 2 1 1', 'status': '缺失', 'deterioration': '其他損傷',
                             'fields': {'deterioration': '其他損傷', 'remark': 'A1 沖蝕'}}],
            }],
        }
        return build_prior_plan(scan, {}, mode='flat', access_path='D\nA1下游徒步下橋', access_aux='無')

    def test_word_com_scripts_disable_alerts_and_release_com(self):
        src_single = inspect.getsource(prior_sheet_docx._word_to_pdf)
        src_batch = inspect.getsource(prior_sheet_docx._word_batch_to_pdf)
        for src in (src_single, src_batch):
            self.assertIn('DisplayAlerts=0', src)
            self.assertIn('ReleaseComObject', src)

    def test_export_prior_xlsx_and_batch_pdfs(self):
        p1 = self._sample_plan('橋甲')
        p2 = self._sample_plan('橋乙')
        with tempfile.TemporaryDirectory() as td:
            xlsx = export_prior_xlsx([p1, p2], Path(td) / '前期.xlsx', include_check_col=True)
            wb = load_workbook(xlsx)
            self.assertEqual(wb.sheetnames, ['橋甲', '橋乙'])
            ws = wb['橋甲']
            all_text = '\n'.join(str(c.value or '') for row in ws.iter_rows() for c in row)
            self.assertIn('A1下游徒步下橋', all_text)
            self.assertIn('現場核對', all_text)

            def fake_conv(docx, pdf, _timeout):
                Path(pdf).write_bytes(b'%PDF-1.4 mock')
                return True

            with mock.patch.object(prior_sheet_docx, 'CONVERTERS', [fake_conv]):
                pdfs = export_prior_pdfs([(p1, Path(td) / 'a.pdf'), (p2, Path(td) / 'b.pdf')])
            self.assertEqual(len(pdfs), 2)
            self.assertTrue(all(p.is_file() for p in pdfs))


class P0CredentialsAndStorageTests(unittest.TestCase):
    def test_find_missing_vault_tokens_reports_copied_profiles(self):
        class EmptyVault:
            def read(self, _target):
                return None

        raw = {
            'google_profiles': {
                '115年北雲林': {'url': 'https://script.google.com/macros/s/abc/exec', 'token': '', 'token_in_vault': True},
                '空白網址': {'url': '', 'token': '', 'token_in_vault': True},
            },
            'rules_cloud': {'url': 'https://script.google.com/macros/s/xyz/exec', 'token': '', 'token_in_vault': True},
        }
        with mock.patch.object(credentials, 'available', return_value=True), \
             mock.patch.object(credentials, 'vault', return_value=EmptyVault()):
            missing = credentials.find_missing_vault_tokens(raw)
        self.assertEqual(missing, ['Google 試算表「115年北雲林」', 'Google 規則管理表'])

    def test_profiles_export_import_preserves_sheet_url(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'profiles.json'
            write_profiles(p, {
                '北雲林': {'url': 'https://script.google.com/a', 'token': 'tok1', 'sheet_url': 'https://docs.google.com/spreadsheets/d/123'},
                '南投': {'url': 'https://script.google.com/b', 'token': 'tok2'},
            })
            loaded = read_profiles(p)
            self.assertEqual(loaded['北雲林']['sheet_url'], 'https://docs.google.com/spreadsheets/d/123')
            self.assertNotIn('sheet_url', loaded['南投'])

    def test_match_existing_township_folder_prevents_split(self):
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / 'scan'
            (store / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata').mkdir(parents=True)
            self.assertEqual(match_existing_township_folder(store, '雲林縣政府', '莿桐'), '13.莿桐')
            self.assertEqual(match_existing_township_folder(store, '雲林縣政府', '13.莿桐'), '13.莿桐')
            self.assertEqual(match_existing_township_folder(store, '雲林縣政府', '西螺'), '西螺')


class P1CloudStatsSessionAndCompletedTests(unittest.TestCase):
    def test_cloud_get_stats_and_legacy_fallback(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            legacy = False
            def log_message(self, *args):
                pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode('utf-8'))
                if body['action'] == 'stats':
                    out = ({'ok': False, 'error': '不支援的操作：stats'} if self.__class__.legacy else {
                        'ok': True, 'stats': {'total': 10, 'done': 4, 'with_path': 7, 'by_sheet': [{'sheet': '13.莿桐', 'total': 10, 'done': 4, 'with_path': 7}]},
                    })
                elif body['action'] == 'list_bridges':
                    out = {
                        'ok': True, 'sheets': ['13.莿桐'],
                        'bridges': [
                            {'sheet': '13.莿桐', 'id': '1', 'name': '甲', 'done': '2026-11-29', 'access_path': 'D'},
                            {'sheet': '13.莿桐', 'id': '2', 'name': '乙', 'done': '', 'access_path': ''},
                        ],
                    }
                else:
                    out = {'ok': False, 'error': 'bad'}
                raw = json.dumps(out, ensure_ascii=False).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = socketserver.TCPServer(('127.0.0.1', 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            client = GoogleSheetClient(f'http://127.0.0.1:{srv.server_address[1]}/exec', 'tok')
            Handler.legacy = False
            st = client.get_stats()
            self.assertEqual((st['total'], st['done'], st['with_path']), (10, 4, 7))
            Handler.legacy = True
            st2 = client.get_stats()
            self.assertEqual((st2['total'], st2['done'], st2['with_path']), (2, 1, 1))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_session_expired_detection(self):
        self.assertTrue(issubclass(SessionExpiredError, FetchError))
        self.assertTrue(is_login_redirect('https://bms2.iot.gov.tw/public/public/login/', '', 'https://bms2.iot.gov.tw/bms3/inspect/inspect/search/'))
        self.assertFalse(is_login_redirect('https://bms2.iot.gov.tw/public/public/login/', '', 'https://bms2.iot.gov.tw/public/public/login/'))
        self.assertTrue(is_login_redirect('https://bms2.iot.gov.tw/bms3/foo', '<form><input id="user"><input id="password"></form>', 'https://bms2.iot.gov.tw/bms3/foo'))
        self.assertFalse(is_login_redirect('https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,1/', '<html>der_content</html>'))

    def test_completed_output_discover_read_and_rebuild_sources(self):
        with tempfile.TemporaryDirectory() as td:
            temp_dir = Path(td) / 'temp'
            out_path = temp_dir / '雲林縣政府' / '13.莿桐' / NOW_OUTPUT_FOLDER / '2026-11-29-莿桐N6-完成.json'
            payload = {
                'version': 2,
                'exported_at': '2026-11-29T10:00:00',
                'bridge': '莿桐N6',
                'inventory_id': '22454',
                'county': '雲林縣政府',
                'township': '13.莿桐',
                'current_date': '2026-11-29',
                'prior_date': '2024-04-14',
                'mode': 'normal',
                'header': {
                    'current': {'橋梁名稱': '莿桐N6', '橋梁編號': '13-006', '檢測日期': '2026-11-29', '檢測員意見': '1.測試。橋下淨高：H=3.5m'},
                    'prior': {'檢測日期': '2024-04-14', '檢測員意見': '橋下淨高: 3.5m'},
                },
                'comparison': [
                    {'key': 'k1', 'component': '橋面板', 'auto_kind': '持續存在', 'final_kind': '持續存在',
                     'prior': {'deru': '2 2 2 2', 'deterioration': '滲水', 'remark': 'S1 滲水', 'repaired': False},
                     'current': {'deru': '2 2 2 2', 'deterioration': '滲水', 'method': '混凝土修復', 'remark': 'S1 滲水'}},
                    {'key': 'k2', 'component': '橋台', 'auto_kind': KIND_REPAIRED, 'final_kind': KIND_REPAIRED,
                     'prior': {'deru': '2 2 2 2', 'deterioration': '裂縫', 'remark': 'A1 裂縫', 'repaired': True},
                     'current': None},
                    {'key': 'k3', 'component': '伸縮縫', 'auto_kind': KIND_NEW, 'final_kind': KIND_NEW,
                     'prior': None,
                     'current': {'deru': '3 2 2 3', 'deterioration': '破損', 'method': '伸縮縫修復', 'remark': 'A2 破損'}},
                ],
                'access': {'access_path': 'D\nA1下游', 'access_aux': '無', 'special_note': '需注意水深'},
                'custom_fields': {'values': {'橋名牌': '完整'}},
                'sync_snapshot': {'basic': {'spans': '1'}, 'railing': '1.05', 'photos_done': True, 'session_done': True},
            }
            write_completed_output(out_path, payload)
            items = discover_completed_outputs(temp_dir)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]['bridge'], '莿桐N6')
            loaded = read_completed_output(out_path)
            src = sources_from_completed(loaded, current_only=True)
            self.assertEqual(src.inventory_id, '22454')
            self.assertEqual(len(src.prior_items), 1)
            self.assertEqual(len(src.new_items), 1)
            self.assertEqual(len(src.repaired_now), 1)
            self.assertEqual(src.access_path, 'D\nA1下游')
            self.assertEqual(src.custom_values, {'橋名牌': '完整'})
            self.assertEqual(src.current_height, '3.50')
            self.assertTrue(src.done)


class P2AtomicAndQualityAuditTests(unittest.TestCase):
    def test_atomic_write_json_clean(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / 'sub' / 'cfg.json'
            atomic_write_json(target, {'k': '中文'})
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'k': '中文'})
            self.assertEqual(list(target.parent.glob('*.tmp')), [])

    def test_audit_before_sync_flags_common_mistakes(self):
        d_u3 = Defect(
            period='本期', row=('f', '1'), component='主梁', label='G1',
            deru='3 3 3 3', deterioration='裂縫',
            fields={'method': '', 'unit_price': '0', 'u': '3', 'remark': 'S1G1 裂縫'},
        )
        pair = Pair(kind=KIND_NEW, prior=None, current=d_u3)
        warnings = audit_before_sync(
            [pair], review=None,
            current_header={'檢測日期': '2024-05-01', '檢測員意見': '橋下淨高：P1=3.2m P1=3.5m P2=45m'},
            current_year='2026',
        )
        joined = '\n'.join(warnings)
        self.assertIn('2024-05-01', joined)
        self.assertIn('未填具體維修工法', joined)
        self.assertIn('單價為 0', joined)
        self.assertIn('墩號重複', joined)
        self.assertIn('數值偏大', joined)

        # 正常資料應回傳空清單
        d_ok = Defect(
            period='本期', row=('f', '1'), component='主梁', label='G1',
            deru='3 3 3 3', deterioration='裂縫',
            fields={'method': '環氧樹脂灌注', 'unit_price': '2500', 'u': '3', 'remark': 'S1G1 裂縫'},
        )
        ok_warnings = audit_before_sync(
            [Pair(kind=KIND_NEW, prior=None, current=d_ok)],
            review=None,
            current_header={'檢測日期': '2026-11-29', '檢測員意見': '橋下淨高：P1=3.2m P2=4.5m'},
            current_year='2026',
        )
        self.assertEqual(ok_warnings, [])

    def test_audit_reads_site_price_field(self):
        """網站表單的單價欄位名稱是 price：有填 4000 不可再提醒「單價為 0 或空白」（6.3.002，二崙N37 橋面板）。"""
        filled = Defect(period='本期', row=('f', '1'), component='橋面板', label='S1',
                        deru='3 2 3 3', deterioration='混凝土剝落、破碎、鋼筋外露、銹蝕',
                        fields={'method': '混凝土修復，鋼筋銹蝕處理，水刀鑿除', 'price': '4000', 'u': '3',
                                'remark': 'S1-0-0~2-6 混凝土蜂窩鋼筋外露'})
        blank = Defect(period='本期', row=('f', '2'), component='橋面板', label='S2',
                       deru='3 2 3 3', deterioration='混凝土剝落、破碎、鋼筋外露、銹蝕',
                       fields={'method': '混凝土修復，鋼筋銹蝕處理，水刀鑿除', 'price': '', 'u': '3', 'remark': 'x'})
        head = {'檢測日期': '2026-12-07'}
        ok = audit_before_sync([Pair(kind=KIND_NEW, prior=None, current=filled)], current_header=head, current_year='2026')
        self.assertEqual(ok, [])
        bad = audit_before_sync([Pair(kind=KIND_NEW, prior=None, current=blank)], current_header=head, current_year='2026')
        self.assertTrue(any('單價為 0 或空白' in w for w in bad))


class PriorIntegrityAndSelfHealingTests(unittest.TestCase):
    def _good_prior(self, inv_id='22454'):
        return {
            'header': {'橋梁名稱': '莿桐N6', '檢測日期': '2024-04-14'},
            'rows': [{
                'component': '橋台', 'label': 'A1', 'keys': {'inventory_id': inv_id},
                'ok': True, 'check': '',
                'defects': [{'status': '缺失', 'fields': {'deterioration': '裂縫', 'remark': 'A1 裂縫'}}],
            }],
        }

    def test_validate_prior_scan_catches_incomplete_and_preserves_valid(self):
        from bridgefill.site.scan import validate_prior_scan
        good = self._good_prior()
        self.assertEqual(validate_prior_scan(good, expected_inventory_id='22454'), (True, ''))
        # 首次檢測空白前期允許
        self.assertEqual(validate_prior_scan({'first_inspection': True, 'rows': [], 'header': {}}), (True, ''))
        # 網站既有筆數差異（非網路讀取失敗）且明細完整：允許沿用，避免無窮重掃
        count_quirk = self._good_prior()
        count_quirk['rows'][0]['ok'] = False
        count_quirk['rows'][0]['check'] = '主頁顯示 2 筆，第一級只列 1 筆'
        self.assertTrue(validate_prior_scan(count_quirk)[0])

        # 空列、讀取失敗、缺第二級欄位、ID不符 全部攔截
        self.assertFalse(validate_prior_scan({'header': {'橋梁名稱': '甲', '檢測日期': '2024-01-01'}, 'rows': []})[0])
        bad_read = self._good_prior()
        bad_read['rows'][0]['ok'] = False
        bad_read['rows'][0]['check'] = '第二級檢視頁讀取失敗（ID 99），請重掃'
        ok, reason = validate_prior_scan(bad_read)
        self.assertFalse(ok)
        self.assertIn('讀取失敗', reason)

        empty_fields = self._good_prior()
        empty_fields['rows'][0]['defects'][0]['fields'] = {}
        ok, reason = validate_prior_scan(empty_fields)
        self.assertFalse(ok)
        self.assertIn('缺少第二級明細欄位', reason)

        ok, reason = validate_prior_scan(good, expected_inventory_id='99999')
        self.assertFalse(ok)
        self.assertIn('二代系統ID不符', reason)

    def test_scan_inspection_does_not_swallow_session_expired(self):
        from bridgefill.site.scan import scan_inspection
        from test_pages import WITH_STATUS, main_page

        def boom(_url):
            raise SessionExpiredError('BMS2 網站登入已逾時')

        with self.assertRaises(SessionExpiredError):
            scan_inspection(main_page(WITH_STATUS), boom, mode='view')

    def test_prebuilt_prior_self_heals_broken_cache_and_protects_same_name_bridge(self):
        from types import SimpleNamespace
        from bridgefill.ui.scan_pipeline_mixin import ScanPipelineMixin

        class DummyHost(ScanPipelineMixin):
            def __init__(self, root: Path):
                self.scan_dir = root / 'temp' / 'scan'
                self.store_dir = root / 'scan'
                self.temp_dir = root / 'temp'
                self.login_agency = ''
                self.logs = []
            def log(self, msg):
                self.logs.append(msg)
            def safe_name(self, name):
                return name

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            host = DummyHost(root)
            # 1) 損毀的半截 JSON → 自動搬到備份並回傳 None 觸發重掃
            bad_file = host.store_dir / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / '2024-04-14-莿桐N6-前期.json'
            bad_file.parent.mkdir(parents=True)
            bad_file.write_text('{"header": {"橋梁名稱": "莿桐N6"', encoding='utf-8')
            rec = SimpleNamespace(date='2024-04-14', agency='雲林縣政府', inventory_id='22454')
            self.assertIsNone(host.prebuilt_prior(rec, '莿桐N6'))
            self.assertFalse(bad_file.exists())
            self.assertTrue(list((root / 'backup' / '不完整前期備份').glob('*莿桐N6-前期.json')))

            # 2) 同名異橋（ID 88888）的完整檔 → 查詢 ID 22454 時略過但絕不搬走他橋檔案
            other_file = host.store_dir / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / '2024-04-14-莿桐N6-前期.json'
            other_file.write_text(json.dumps(self._good_prior(inv_id='88888'), ensure_ascii=False), encoding='utf-8')
            self.assertIsNone(host.prebuilt_prior(rec, '莿桐N6'))
            self.assertTrue(other_file.is_file())
            # 用正確 ID 88888 查詢則正常沿用
            rec_other = SimpleNamespace(date='2024-04-14', agency='雲林縣政府', inventory_id='88888')
            self.assertIsNotNone(host.prebuilt_prior(rec_other, '莿桐N6'))


class SmartCompletionDetectionTests(unittest.TestCase):
    """5.2.001.0：同事手動完成（綠底／本期淨高／新增劣化）與已拆除／已損毀／待移交免檢智慧判讀。"""

    def test_green_fill_and_status_classifier(self):
        from bridgefill.core.scheduler import classify_bridge_status, is_green_fill

        for ok_hex in ('#b7e1cd', 'FFB7E1CD', 'FF92D050', '#92d050', '#d9ead3', '#e2efda', '#c6efce'):
            self.assertTrue(is_green_fill(ok_hex), f'expected green: {ok_hex}')
        for non_green in ('#ffffff', 'FFFFFFFF', '#ffff00', 'FFFFFF00', '#f4cccc', '#f8cbad', '', 'invalid'):
            self.assertFalse(is_green_fill(non_green), f'expected non-green: {non_green}')

        # 免檢優先
        ex = classify_bridge_status(special_note='資料標示已拆除', name='仁愛橋-647')
        self.assertTrue(ex['exempt'])
        self.assertFalse(ex['done'])
        self.assertEqual(ex['done_kind'], 'exempt')
        self.assertEqual(ex['exempt_reason'], '已拆除')

        # 程式完成
        prog = classify_bridge_status(done_val='2026-11-29')
        self.assertTrue(prog['done'])
        self.assertEqual(prog['done_kind'], 'program')

        # 同事手填（綠底 / 淨高 / 新增劣化）
        man_bg = classify_bridge_status(name_bg='FF92D050', new_defects=['無', '無', '無'])
        self.assertTrue(man_bg['done'])
        self.assertEqual(man_bg['done_kind'], 'manual')
        self.assertIn('橋名綠底', man_bg['done_reason'])

        man_def = classify_bridge_status(new_defects=['無', '1.橋護欄高度不足110cm', '無'])
        self.assertTrue(man_def['done'])
        self.assertEqual(man_def['done_kind'], 'manual')
        self.assertIn('新增劣化', man_def['done_reason'])

        man_h = classify_bridge_status(height_now='P01=2.60', new_defects=['無', '無', '無'])
        self.assertTrue(man_h['done'])
        self.assertEqual(man_h['done_kind'], 'manual')
        self.assertIn('本期淨高', man_h['done_reason'])

        # 真正未完成（三欄都填「無」、沒有日期、沒有綠底、沒有本期淨高）
        pend = classify_bridge_status(name_bg='FFFFFF00', new_defects=['無', '無', '無'])
        self.assertFalse(pend['done'])
        self.assertFalse(pend['exempt'])
        self.assertEqual(pend['done_kind'], '')

    def test_load_list_bridges_local_excel_smart_detection(self):
        from openpyxl import Workbook
        from openpyxl.styles import PatternFill
        from bridgefill.core.scheduler import load_list_bridges

        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / 'list.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '13.莿桐'
            ws.append([
                '序號', '二代系統ID', '橋梁編號', '橋梁名稱', '跨數', '下橋路徑(ABCD)',
                '115年新增劣化(U=1)', '115年新增劣化(U=2)', '115年新增劣化(U≧3)',
                '本期梁下淨高(m)', '其他檢測特殊情形\nex:水深無法檢測..', '系統填寫完成',
            ])
            ws.append([1, '1001', 'C01', '莿桐N6', 2, 'C級：徒步', '無', '無', '無', '3.5', '', '2026-11-29'])
            ws.append([2, '1002', 'C02', '半治橋', 1, '', '無', '1.橋護欄高度不足110cm', '無', '', '', ''])
            ws.append([3, '1003', 'C03', '長安一號橋', 1, '', '無', '無', '無', '3.1', '', ''])
            ws.append([4, '1004', 'C04', '德安橋', 1, '', '無', '無', '無', '', '', ''])
            ws.append([5, '1005', 'C05', '行度橋', 1, 'C級：徒步', '無', '無', '無', '', '', ''])
            ws.append([6, '1006', 'C06', '仁愛橋-647', 1, '', '無', '無', '無', '', '資料標示已拆除', ''])
            # 德安橋：橋名人工塗 Excel 綠底 (#92D050)；行度橋：黃底 (#FFFF00)
            ws.cell(5, 4).fill = PatternFill('solid', fgColor='FF92D050')
            ws.cell(6, 4).fill = PatternFill('solid', fgColor='FFFFFF00')
            wb.save(xlsx)

            cat = load_list_bridges(local_path=xlsx)
            by_name = {b['name']: b for b in cat['bridges']}
            self.assertEqual(by_name['莿桐N6']['done_kind'], 'program')
            self.assertTrue(by_name['莿桐N6']['done'])

            self.assertEqual(by_name['半治橋']['done_kind'], 'manual')
            self.assertTrue(by_name['半治橋']['done'])

            self.assertEqual(by_name['長安一號橋']['done_kind'], 'manual')
            self.assertTrue(by_name['長安一號橋']['done'])

            self.assertEqual(by_name['德安橋']['done_kind'], 'manual')
            self.assertTrue(by_name['德安橋']['done'])
            self.assertIn('橋名綠底', by_name['德安橋']['done_reason'])

            self.assertEqual(by_name['行度橋']['done_kind'], '')
            self.assertFalse(by_name['行度橋']['done'])
            self.assertFalse(by_name['行度橋']['exempt'])
            self.assertEqual(by_name['行度橋']['access_path'], 'C級：徒步')

            self.assertEqual(by_name['仁愛橋-647']['done_kind'], 'exempt')
            self.assertTrue(by_name['仁愛橋-647']['exempt'])
            self.assertFalse(by_name['仁愛橋-647']['done'])
            self.assertEqual(by_name['仁愛橋-647']['exempt_reason'], '已拆除')

    def test_load_list_bridges_google_v521_and_legacy_fallback(self):
        from bridgefill.core.scheduler import load_list_bridges

        class NewGoogle:
            def list_bridges(self):
                return {
                    'sheets': ['13.莿桐'],
                    'bridges': [
                        {'sheet': '13.莿桐', 'row': 2, 'name': '莿桐N6', 'id': '1001', 'spans': '2',
                         'done': '2026-11-29', 'done_kind': 'program', 'done_reason': '系統填寫完成', 'exempt': False, 'exempt_reason': ''},
                        {'sheet': '13.莿桐', 'row': 3, 'name': '德安橋', 'id': '1004', 'spans': '1',
                         'done': 'manual', 'done_kind': 'manual', 'done_reason': '橋名綠底', 'exempt': False, 'exempt_reason': ''},
                        {'sheet': '13.莿桐', 'row': 4, 'name': '仁愛橋-647', 'id': '1006', 'spans': '1',
                         'done': '', 'done_kind': 'exempt', 'done_reason': '', 'exempt': True, 'exempt_reason': '已拆除'},
                    ],
                }

        cat = load_list_bridges(google_client=NewGoogle())
        by_name = {b['name']: b for b in cat['bridges']}
        self.assertEqual(by_name['莿桐N6']['done_kind'], 'program')
        self.assertEqual(by_name['德安橋']['done_kind'], 'manual')
        self.assertTrue(by_name['德安橋']['done'])
        self.assertTrue(by_name['仁愛橋-647']['exempt'])
        self.assertFalse(by_name['仁愛橋-647']['done'])

        # 舊版 Code.gs 沒有 done_kind 時，自動從 export_all 判讀同事手填與已拆除
        class LegacyGoogle:
            def list_bridges(self):
                return {
                    'sheets': ['13.莿桐'],
                    'bridges': [
                        {'sheet': '13.莿桐', 'row': 2, 'name': '半治橋', 'id': '1002', 'spans': '1', 'done': ''},
                        {'sheet': '13.莿桐', 'row': 3, 'name': '仁愛橋-647', 'id': '1006', 'spans': '1', 'done': ''},
                        {'sheet': '13.莿桐', 'row': 4, 'name': '東新橋', 'id': '1007', 'spans': '1', 'done': ''},
                    ],
                }

            def export_all(self):
                return {
                    'ok': True,
                    'sheets': [{
                        'name': '13.莿桐',
                        'headers': ['序號', '二代系統ID', '橋梁名稱', '跨數', '115年新增劣化(U=2)', '本期梁下淨高(m)', '其他檢測特殊情形'],
                        'rows': [
                            ['1', '1002', '半治橋', '1', '1.橋護欄高度不足110cm', '', ''],
                            ['2', '1006', '仁愛橋-647', '1', '無', '', '資料標示已拆除'],
                            ['3', '1007', '東新橋', '1', '無', '', ''],
                        ],
                    }],
                }

        lcat = load_list_bridges(google_client=LegacyGoogle())
        lby = {b['name']: b for b in lcat['bridges']}
        self.assertEqual(lby['半治橋']['done_kind'], 'manual')
        self.assertTrue(lby['半治橋']['done'])
        self.assertTrue(lby['仁愛橋-647']['exempt'])
        self.assertFalse(lby['東新橋']['done'])
        self.assertFalse(lby['東新橋']['exempt'])

    def test_code_gs_smart_status_helpers_and_cloud_progress_text(self):
        from types import SimpleNamespace
        from bridgefill.ui.bridge_list_mixin import BridgeListMixin

        repo_root = Path(__file__).resolve().parent.parent
        code_gs = (repo_root / 'templates' / 'scripts' / 'Code.gs').read_text(encoding='utf-8')
        for token in ('isGreenHex', 'hasMeaningfulValue', 'findExemptReason', 'classifyRowStatus', 'done_manual', 'active_total'):
            self.assertIn(token, code_gs)

        class DummyMixin(BridgeListMixin):
            def __init__(self):
                self._cloud_stats_cache = {
                    'https://script.google.com/macros/s/demo/exec': {
                        'total': 104,
                        'active_total': 100,
                        'done': 68,
                        'done_program': 23,
                        'done_manual': 45,
                        'exempt': 4,
                        'with_path': 31,
                        'at': '21:00',
                        'by_sheet': [
                            {'sheet': '13.莿桐', 'total': 68, 'active_total': 66, 'done': 34, 'done_program': 12, 'done_manual': 22, 'exempt': 2, 'with_path': 10},
                        ],
                    },
                }

        host = DummyMixin()
        text = host._format_cloud_status_text(SimpleNamespace(url='https://script.google.com/macros/s/demo/exec'))
        self.assertIn('68／100 座', text)
        self.assertIn('程式 23＋同事手填 45', text)
        self.assertIn('免檢／異動 4 座', text)

    def test_batch_progress_panel_and_duration_formatting(self):
        from PySide6.QtWidgets import QApplication, QFrame, QLabel, QProgressBar, QPushButton
        from bridgefill.ui.list_batch_mixin import ListBatchMixin, format_batch_duration

        self.assertEqual(format_batch_duration(42), '42 秒')
        self.assertEqual(format_batch_duration(125), '2 分 5 秒')
        self.assertEqual(format_batch_duration(3660), '1 小時 1 分')

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        class DummyBatchHost(ListBatchMixin):
            def __init__(self):
                self.stopped_called = False
                self.list_batch_frame = QFrame()
                self.list_batch_title = QLabel()
                self.list_batch_bar = QProgressBar()
                self.list_batch_meta = QLabel()
                self.list_batch_detail = QLabel()
                self.list_batch_stop_btn = QPushButton()
                self.batch_label = QLabel()
                self.batch_bar = QProgressBar()

            def stop(self):
                self.stopped_called = True

        host = DummyBatchHost()
        host._begin_batch_progress('建立前期劣化資料（13.莿桐）', 10)
        self.assertFalse(host.list_batch_frame.isHidden())
        self.assertFalse(host.batch_bar.isHidden())
        self.assertEqual(host.list_batch_bar.maximum(), 10)
        self.assertEqual(host.list_batch_bar.value(), 0)

        host._batch_state['started'] -= 20.0
        host._update_batch_progress(3, 10, bridge='半治橋', done=2, failed=0, completed=2)
        self.assertEqual(host.list_batch_bar.value(), 2)
        self.assertEqual(host.batch_bar.value(), 2)
        self.assertIn('第 3／10 座', host.list_batch_title.text())
        self.assertIn('預估剩餘約', host.list_batch_meta.text())

        host._set_batch_substep('掃描中 4／12：主梁')
        self.assertIn('半治橋', host.list_batch_detail.text())
        self.assertIn('掃描中 4／12：主梁', host.list_batch_detail.text())

        host._on_list_batch_action_clicked()
        self.assertTrue(host.stopped_called)

        host._finish_batch_progress('建立前期劣化資料（13.莿桐）：完成 2／10 座', stopped=True)
        self.assertTrue(host.batch_bar.isHidden())
        self.assertEqual(host.list_batch_stop_btn.text(), '✕ 隱藏')
        host._on_list_batch_action_clicked()
        self.assertTrue(host.list_batch_frame.isHidden())


if __name__ == '__main__':
    unittest.main()
