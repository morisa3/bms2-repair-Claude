"""6.1：歷史紀錄依總表分組、填報狀態四分類（已外業待填＝有系統檢測完成日期但總表未填）、排程模式 C。"""
import json
import tempfile
import unittest
from pathlib import Path

from bridgefill.core.review import NO_BOOK, group_sessions_by_book, saved_sessions, session_book
from bridgefill.core.scheduler import (
    FILL_DONE, FILL_FIELD_PENDING, FILL_MANUAL, FILL_NOT_INSPECTED, field_pending_bridges, fill_status,
)

BOOK = '115年度北雲林待檢核橋梁總表'


class FillStatusTests(unittest.TestCase):
    def test_four_states(self):
        self.assertEqual(fill_status({'done': True, 'done_kind': 'program', 'inspect_date': '2026-11-02'}), FILL_DONE)
        self.assertEqual(fill_status({'done': True, 'done_kind': 'manual'}), FILL_MANUAL)
        self.assertEqual(fill_status({'inspect_date': '2026-11-02', 'access_path': 'D'}), FILL_FIELD_PENDING)
        self.assertEqual(fill_status({'access_path': 'D'}), FILL_NOT_INSPECTED)     # 只有下橋路徑、沒有系統日期：未完成檢測
        self.assertEqual(fill_status({'exempt': True, 'inspect_date': '2026-11-02'}), '')

    def test_field_pending_sorted_by_date(self):
        bridges = [{'name': 'B', 'inspect_date': '2026-11-20'}, {'name': 'A', 'inspect_date': '2026-11-02'},
                   {'name': 'C', 'done': True, 'inspect_date': '2026-11-01'}, {'name': 'D'},
                   {'name': 'E', 'exempt': True, 'inspect_date': '2026-11-01'}]
        self.assertEqual([b['name'] for b in field_pending_bridges(bridges)], ['A', 'B'])


class HistoryBookTests(unittest.TestCase):
    def write(self, path, name, date, book=''):
        path.mkdir(parents=True, exist_ok=True)
        head = {'橋梁名稱': name, '檢測日期': date, '管理機關': '雲林縣政府'}
        if book:
            head['總表名稱'] = book
        (path / f'{date}-{name}-本期.json').write_text(json.dumps({'header': head, 'rows': []}), encoding='utf-8')

    def test_sessions_grouped_by_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp) / 'temp'
            self.write(temp / '雲林縣政府' / BOOK / '01.斗六' / 'now-brigdedata', '北祥橋', '2026-11-02')
            self.write(temp / '雲林縣政府' / '別的總表' / '05.西螺' / 'now-brigdedata', '西螺橋', '2026-11-03', '別的總表')
            self.write(temp / '雲林縣政府' / '01.斗六' / 'now-brigdedata', '舊橋', '2026-10-01')
            sessions = saved_sessions(temp / 'scan', Path(tmp) / 'review')
            self.assertEqual({s['bridge']: s['book'] for s in sessions}, {'北祥橋': BOOK, '西螺橋': '別的總表', '舊橋': ''})
            groups = group_sessions_by_book(sessions, current='別的總表')
            self.assertEqual([g for g, _ in groups], ['別的總表', BOOK, NO_BOOK])     # 目前總表最前、舊資料最後

    def test_session_book_from_header_first(self):
        self.assertEqual(session_book(Path('t/a/b/c/now-brigdedata/x.json'), Path('t'), {'總表名稱': 'X'}), 'X')
        self.assertEqual(session_book(Path('t/a/c/now-brigdedata/x.json'), Path('t'), {}), '')


if __name__ == '__main__':
    unittest.main()
