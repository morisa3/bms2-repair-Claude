"""v5.7.000.0 測試：單期照片自動開單一視窗、不分跨 A/S/P 排序、前期建檔 8 欄靠左＋不寫 4 個是否欄、SessionExpiredError 放行與 QToolTip 高對比。"""
from types import SimpleNamespace
import unittest

from openpyxl import Workbook

from bridgefill.core import bridge_list as bl
from bridgefill.core.list_layout import fit_rows, left_aligned_column
from bridgefill.core.matching import Defect, Pair
from bridgefill.core.prior_sheet import build_prior_plan
from bridgefill.ui import theme
from bridgefill.ui.fetcher import SessionExpiredError
from bridgefill.ui.list_batch_mixin import ListBatchMixin
from bridgefill.ui.review_card import ReviewCard


def _row(comp, cols, deru='1 _ _ _', status='良好', defects=None):
    return {
        'component': comp,
        'columns': cols,
        'deru': deru,
        'status': '缺失' if defects else status,
        'defects': defects or [],
    }


def _defect(deru, det, remark):
    return {
        'deru': deru,
        'status': '缺失',
        'deterioration': det,
        'fields': {'deterioration': det, 'method': '修補', 'amount': '1', 'unit': '處', 'remark': remark},
    }


class V57FeaturesTest(unittest.TestCase):
    def test_single_side_photo_choice_auto_detects_ignoring_manual_checks(self):
        # 僅有前期照片（即使只勾「本期」或全不勾，仍應自動回傳 'prior'）
        prior_only = Pair(
            '漏建',
            Defect('前期', ('abutment', '1'), '橋台', 'A1', '2211', '裂縫', {}, der_id='10', inspect_id='100'),
            None,
        )
        # 僅有本期照片（即使只勾「前期」或全不勾，仍應自動回傳 'current'）
        current_only = Pair(
            '新增',
            None,
            Defect('本期', ('abutment', '1'), '橋台', 'A1', '2211', '裂縫', {}, der_id='20', inspect_id='200'),
        )
        # 前後期皆有（成功配對）：依使用者勾選決定
        both_sides = Pair(
            '沿用',
            Defect('前期', ('abutment', '1'), '橋台', 'A1', '2211', '裂縫', {}, der_id='10', inspect_id='100'),
            Defect('本期', ('abutment', '1'), '橋台', 'A1', '2211', '裂縫', {}, der_id='20', inspect_id='200'),
        )

        class FakeCard:
            pair = None
            photo_sides = lambda self: self._sides

        card = FakeCard()
        card._sides = ('current',)
        self.assertEqual(ReviewCard.photo_choice(card, prior_only), 'prior')
        card._sides = ()
        self.assertEqual(ReviewCard.photo_choice(card, prior_only), 'prior')
        self.assertEqual(ReviewCard.photo_choice(card, current_only), 'current')

        card._sides = ('prior',)
        self.assertEqual(ReviewCard.photo_choice(card, current_only), 'current')
        self.assertEqual(ReviewCard.photo_choice(card, both_sides), 'prior')

        card._sides = ('prior', 'current')
        self.assertEqual(ReviewCard.photo_choice(card, both_sides), 'compare')

        card._sides = ()
        self.assertEqual(ReviewCard.photo_choice(card, both_sides), '')

    def test_flat_prior_sheet_sorts_rows_in_a_s_p_order(self):
        scan = {
            'header': {'橋梁名稱': '排序測試橋', '總橋孔數': '2', '檢測日期': '2025-06-01'},
            'rows': [
                # 故意打亂順序：P2, S2, A2, P1, S1, A1
                _row('支承／支承墊／阻尼裝置', {'位置': '橋墩(P)', '編號': 'P2'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋孔(S)', '編號': 'S2'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋台(A)', '編號': 'A2'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋墩(P)', '編號': 'P1'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋孔(S)', '編號': 'S1'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋台(A)', '編號': 'A1'}, '1 _ _ _'),
                # 橋尾先於橋頭輸入，應自動排成 橋頭(A1) → 橋尾(A2)
                _row('引道路堤', {'引道路堤位置': '橋尾'}, '1 _ _ _'),
                _row('引道路堤', {'引道路堤位置': '橋頭'}, '1 _ _ _'),
            ],
        }
        plan = build_prior_plan(scan, mode='flat')
        blocks = {b.display_name: b for z in plan.zones for g in z.groups for b in g.blocks}
        bearing_ids = [e.columns['編號'] for e in blocks['支承／支承墊／阻尼裝置'].entries]
        self.assertEqual(bearing_ids, ['A1', 'A2', 'S1', 'S2', 'P1', 'P2'])
        embank_locs = [e.columns['引道路堤位置'] for e in blocks['引道路堤'].entries]
        self.assertEqual(embank_locs, ['橋頭', '橋尾'])

    def test_prior_only_build_skips_four_yes_no_fields_but_keeps_prior_and_repairs(self):
        # 前期建檔（new_items=None）：寫入前期觀測劣化／過去維修／已維修構件，但不寫護欄／雜物／鹽害／六張照片
        sources = bl.Sources(
            inventory_id='22881',
            header={'橋梁名稱': '測試橋', '檢測日期': '2024-04-18', '橋下有無堆放雜物': '否', '是否疑似鹽害橋梁': '否'},
            basic={'spans': '1'},
            prior_items=[],
            new_items=None,
            repairs=[],
            railing='0.9',
            photos_done=True,
        )
        _, values, _ = bl.build(sources)
        self.assertIn('prior1', values)
        self.assertIn('repairs', values)
        self.assertIn('repaired', values)
        for forbidden in ('guard', 'waste', 'salt', 'photos'):
            self.assertNotIn(forbidden, values)

        # 日常核對同步（new_items 不為 None）：4 個（是/否）欄照常寫入
        sources_now = bl.Sources(
            inventory_id='22881',
            header={'橋梁名稱': '測試橋', '檢測日期': '2026-11-19', '橋下有無堆放雜物': '否', '是否疑似鹽害橋梁': '否'},
            basic={'spans': '1'},
            prior_items=[],
            new_items=[],
            current_entries=[],
            railing='0.9',
            photos_done=True,
        )
        _, values_now, _ = bl.build(sources_now)
        for required in ('guard', 'waste', 'salt', 'photos'):
            self.assertIn(required, values_now)

    def test_eight_defect_and_repair_columns_default_left_aligned(self):
        wb = Workbook()
        ws = wb.active
        headers = [
            '序號',
            '前期觀測劣化\n(U=1)', '前期觀測劣化\n(U=2)', '前期觀測劣化\n(U≧3)',
            '115年新增劣化\n(U=1)', '115年新增劣化\n(U=2)', '115年新增劣化\n(U≧3)',
            '過去維修紀錄\n(列出過去維修紀錄)', '已維修構件狀況',
            '護欄高度不足\n(是/否)',
        ]
        ws.append(headers)
        ws.append([1, '無', 'A1橋台裂縫', '無', '', '', '', '無', '無', '是'])
        fit_rows(ws)

        # 序號與是／否欄維持置中；8 欄（含單行「無」與空白格）一律左側對齊
        self.assertEqual(ws.cell(2, 1).alignment.horizontal, 'center')
        for col in range(2, 10):
            self.assertTrue(left_aligned_column(headers[col - 1]))
            self.assertEqual(ws.cell(2, col).alignment.horizontal, 'left', f'col {col} ({headers[col-1]}) should be left')
        self.assertEqual(ws.cell(2, 10).alignment.horizontal, 'center')

    def test_prior_height_from_comments_propagates_session_expired(self):
        class Dummy(ListBatchMixin):
            def __init__(self):
                self.fetcher = SimpleNamespace(get=lambda _u: (_ for _ in ()).throw(SessionExpiredError('expired')))
            def log(self, _msg):
                pass
            def this_year(self):
                return '2026'

        with self.assertRaises(SessionExpiredError):
            Dummy().prior_height_from_comments('22881', '測試橋')

    def test_tooltip_contrast_tokens(self):
        self.assertEqual(theme.tokens('light')['tooltip_bg'], '#ffffff')
        self.assertEqual(theme.tokens('light')['tooltip_fg'], '#0f172a')
        self.assertEqual(theme.tokens('dark')['tooltip_bg'], '#1e293b')
        self.assertEqual(theme.tokens('dark')['tooltip_fg'], '#f8fafc')
        self.assertIn('QToolTip, QWidget QToolTip', theme.build_stylesheet('light'))

    def test_access_merge_manual_edits_preserves_custom_lines_and_inline_notes(self):
        from bridgefill.core import access as acc
        # 情境 A：先勾選 D + A1上游側，在下方文字框自行多寫一行說明，再補勾 A2上游側 與 長筒雨鞋
        prev_auto = acc.path_text(acc.Access('D', ['A1上游側'], '徒步'))
        prev_text = prev_auto + '\n由北側農路進入，雜草較多'
        new_auto = acc.path_text(acc.Access('D', ['A1上游側', 'A2上游側'], '徒步', ['長筒雨鞋']))
        merged = acc.merge_manual_edits(prev_text, prev_auto, new_auto)
        self.assertEqual(
            merged,
            'D\nA1上游側、A2上游側徒步下橋\n水深需要長筒雨鞋\n由北側農路進入，雜草較多',
        )

        # 情境 B：直接在原本自動行尾端補寫括號說明，再補勾其他位置時仍保留尾段說明
        prev_inline = 'D\nA1上游側徒步下橋（旁有鐵門）'
        merged_inline = acc.merge_manual_edits(prev_inline, prev_auto, new_auto)
        self.assertEqual(
            merged_inline,
            'D\nA1上游側、A2上游側徒步下橋（旁有鐵門）\n水深需要長筒雨鞋',
        )

    def test_write_opinion_allows_matching_live_value_and_force_recovery_from_pending(self):
        import tempfile
        from pathlib import Path
        from bridgefill.core.fill import FillLog, PENDING, DONE
        from bridgefill.ui.filler import FillError, SiteFiller

        html_live = (
            '<html><body><form id="form1" action="/bms3/inspect/inspect/update/">'
            '<table><tr><th>橋梁名稱</th><td>測試橋</td></tr></table>'
            '<input id="chief" value="顏宏宇"/>'
            '<select name="frontside">'
            '<option value="1" selected="selected">里程樁號較小端</option>'
            '<option value="2">竣工圖上之橋頭端</option>'
            '<option value="3">其他</option>'
            '</select>'
            '<textarea id="comment">舊意見</textarea>'
            '<input type="submit" value="送出修改內容"/>'
            '</form></body></html>'
        )
        html_after = html_live.replace('舊意見', '新意見')

        class FakeFiller(SiteFiller):
            def __init__(self):
                self.delay_ms = 0
                self.current_html = html_live
                self.page = SimpleNamespace(
                    dialogs=[], submitted=[], armed=None,
                    runJavaScript=self._run_js,
                    loadFinished=object(),
                )
            def _run_js(self, script):
                if '送出修改內容' in script:
                    self.page.submitted.append('/bms3/inspect/inspect/update/')
                    self.current_html = html_after
                elif '新意見' in script:
                    self.current_html = html_after
            def patient(self, fn, *args):
                return self.current_html
            def get(self, url):
                return self.current_html
            def html(self):
                return self.current_html
            def pause(self, _ms):
                pass
            def wait(self, _sig):
                return True, (True,)

        with tempfile.TemporaryDirectory() as td:
            log = FillLog(Path(td) / 'fill.json')
            url = 'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,999/'

            # 1) 掃描時 before['近端定義'] 為空白，但網站與目標皆已是「里程樁號較小端」：不應誤擋！
            filler = FakeFiller()
            msg = filler.write_opinion(
                url, '舊意見', '新意見', log,
                basic={'近端定義': '里程樁號較小端'},
                expected_basic={'近端定義': ''},
                expected_bridge='測試橋',
            )
            self.assertIn('一致', msg)
            self.assertEqual(log.get('檢測員意見')['status'], DONE)

            # 2) 卡在 PENDING 時：預設阻擋並附帶 kind='pending'；使用者確認後傳 force=True 可順利解除卡死重送
            log.mark('檢測員意見', PENDING, {'檢測員意見': '新意見'}, '上次待確認')
            filler2 = FakeFiller()
            with self.assertRaises(FillError) as ctx:
                filler2.write_opinion(url, '舊意見', '新意見', log, expected_bridge='測試橋')
            self.assertEqual(ctx.exception.kind, 'pending')
            self.assertIn('近端定義', ctx.exception.live_options)

            msg2 = filler2.write_opinion(url, '舊意見', '新意見', log, expected_bridge='測試橋', force=True)
            self.assertIn('一致', msg2)
            self.assertEqual(log.get('檢測員意見')['status'], DONE)


if __name__ == '__main__':
    unittest.main()
