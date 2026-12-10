"""5.8：存放資料夾多一層「總表名稱」、維修追溯放 pre-brigdedata\\brigde-repair、本期漏檢／良好劣化並存提醒。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bridgefill.core import store_organize
from bridgefill.core.storage import (
    REPAIR_FOLDER, book_segment, check_file_path, match_existing_township_folder, repair_bucket, scan_bucket,
    temp_bucket,
)
from bridgefill.ui.scan_pipeline_mixin import ScanPipelineMixin

BOOK = '115年度北雲林待檢核橋梁總表'


class BookPathTests(unittest.TestCase):
    def test_book_layer(self):
        root = Path('w')
        self.assertEqual(scan_bucket(root / 'scan', '雲林縣政府', '01.斗六', 'pre-brigdedata', BOOK),
                         root / 'scan' / '雲林縣政府' / BOOK / '01.斗六' / 'pre-brigdedata')
        self.assertEqual(temp_bucket(root / 'temp', '雲林縣政府', '01.斗六', 'now-check', BOOK + '.xlsx'),
                         root / 'temp' / '雲林縣政府' / BOOK / '01.斗六' / 'now-check')
        self.assertEqual(repair_bucket(root, '雲林縣政府', '01.斗六', BOOK),
                         root / '雲林縣政府' / BOOK / '01.斗六' / 'pre-brigdedata' / REPAIR_FOLDER)
        # 沒有總表：維持原本兩層
        self.assertEqual(check_file_path(root, '雲林縣政府', '01.斗六', '2026-01-02', '北祥橋'),
                         root / '雲林縣政府' / '01.斗六' / 'now-check' / '2026-01-02-北祥橋-核對.json')
        self.assertEqual(book_segment('a/b.xlsx'), 'a_b')

    def test_match_existing_township_inside_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / '雲林縣政府' / BOOK / '13.莿桐').mkdir(parents=True)
            self.assertEqual(match_existing_township_folder(tmp, '雲林縣政府', '莿桐', BOOK), '13.莿桐')
            self.assertEqual(match_existing_township_folder(tmp, '雲林縣政府', '莿桐'), '莿桐')


class StoreFolderBookTests(unittest.TestCase):
    def window(self, tmp, sheet, book):
        win = SimpleNamespace(store_dir=Path(tmp) / 'scan', temp_dir=Path(tmp) / 'temp', login_agency='',
                              list_sheet=sheet, list_book_name=lambda: book)
        return win

    def test_in_list_uses_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = self.window(tmp, '01.斗六', BOOK)
            folder = ScanPipelineMixin.store_folder(win, 'pre-brigdedata', '雲林縣政府')
            self.assertEqual(folder, Path(tmp) / 'scan' / '雲林縣政府' / BOOK / '01.斗六' / 'pre-brigdedata')

    def test_not_in_list_no_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = self.window(tmp, '', BOOK)
            folder = ScanPipelineMixin.temp_folder(win, 'now-brigdedata', '雲林縣政府', header={'所在鄉區': '斗六市'})
            self.assertEqual(folder, Path(tmp) / 'temp' / '雲林縣政府' / '斗六市' / 'now-brigdedata')

    def test_loaded_file_keeps_its_book(self):
        win = self.window('x', '01.斗六', '別的總表')
        win._sheet_book = ('01.斗六', '')                   # 舊檔沒有記錄總表名稱
        self.assertEqual(ScanPipelineMixin.list_book(win), '')
        win._sheet_book = ('01.斗六', BOOK)
        self.assertEqual(ScanPipelineMixin.list_book(win), BOOK)


class OrganizeBookTests(unittest.TestCase):
    def test_moves_into_book_and_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, scan = Path(tmp) / 'scan', Path(tmp) / 'temp' / 'scan'
            old = store / '雲林縣政府' / '01.斗六' / 'pre-brigdedata'
            old.mkdir(parents=True)
            rows = [{'keys': {'inventory_id': '123'}}]
            head = {'橋梁名稱': '北祥橋', '管理機關': '雲林縣政府'}
            (old / '2025-05-01-北祥橋-前期.json').write_text(json.dumps({'header': head, 'rows': rows}), encoding='utf-8')
            (old / '2020-04-30-北祥橋-前期.json').write_text(
                json.dumps({'header': head, 'rows': rows, 'repair_trigger': True}), encoding='utf-8')
            other = store / '雲林縣政府' / '別的總表' / '01.斗六' / 'pre-brigdedata'
            other.mkdir(parents=True)
            (other / '2024-01-01-北祥橋-前期.json').write_text(json.dumps({'header': head, 'rows': rows}), encoding='utf-8')
            moves, _notes = store_organize.plan([{'name': '北祥橋', 'sheet': '01.斗六', 'inventory_id': '123'}],
                                                store, scan, book=BOOK)
            targets = {s.name: t for s, t in moves}
            base = store / '雲林縣政府' / BOOK / '01.斗六' / 'pre-brigdedata'
            self.assertEqual(targets['2025-05-01-北祥橋-前期.json'], base / '2025-05-01-北祥橋-前期.json')
            self.assertEqual(targets['2020-04-30-北祥橋-前期.json'], base / REPAIR_FOLDER / '2020-04-30-北祥橋-前期.json')
            self.assertNotIn('2024-01-01-北祥橋-前期.json', targets)      # 另一份總表的檔案不搬
            store_organize.apply(moves)
            self.assertEqual(store_organize.find_unorganized_files(store, scan, book=BOOK), [])


class CurrentNoticeTests(unittest.TestCase):
    def test_current_missing_and_mixed(self):
        logs = []
        win = SimpleNamespace(log=logs.append)
        rows = [{'component': '引道路堤護欄', 'label': '橋頭', 'columns': {'位置': '橋頭'}, 'mixed_good': True},
                {'component': '引道路堤護欄', 'label': '橋尾', 'columns': {'位置': '橋尾'}, 'uninspected': True},
                {'component': '橋台', 'label': 'A1', 'columns': {}}]
        text = ScanPipelineMixin.current_scan_notice(win, {'rows': rows})
        self.assertIn('沒有檢測紀錄（漏檢）', text)
        self.assertIn('良好與劣化紀錄', text)
        self.assertIn('程式不會刪除', text)
        self.assertEqual(len(logs), 2)

    def test_nothing_to_say(self):
        win = SimpleNamespace(log=lambda _m: None)
        self.assertEqual(ScanPipelineMixin.current_scan_notice(win, {'rows': [{'component': '橋台'}]}), '')


if __name__ == '__main__':
    unittest.main()
