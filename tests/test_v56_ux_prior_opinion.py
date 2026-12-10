"""v5.6.000.0 測試：日間／夜間雙主題防系統文字轉黑、多跨長度淨寬全寬、全新上下構編排＋漏水分流＋E=0 合併、人行道自動判讀。"""
import unittest

from bridgefill.core.matching import Defect, Pair
from bridgefill.core.opinion import detect_sidewalk, generate
from bridgefill.core.prior_sheet import build_prior_plan
from bridgefill.core.review import Review
from bridgefill.site.pages import parse_spans
from bridgefill.ui import theme


def _row(comp, cols, deru='1 _ _ _', status='良好', defects=None):
    return {
        'component': comp,
        'columns': cols,
        'deru': deru,
        'status': '缺失' if defects else status,
        'defects': defects or [],
    }


def _defect(deru, det, method, amt, unit, remark):
    return {
        'deru': deru,
        'status': '缺失',
        'deterioration': det,
        'fields': {'deterioration': det, 'method': method, 'amount': amt, 'unit': unit, 'remark': remark},
    }


class V56ThemeAndFeaturesTest(unittest.TestCase):
    def test_theme_light_dark_tokens_and_palette_isolation(self):
        light_ss = theme.build_stylesheet('light')
        dark_ss = theme.build_stylesheet('dark')
        self.assertIn('#f3f5f8', light_ss)
        self.assertIn('#0f172a', dark_ss)
        # QCheckBox 不可設 background: transparent（會導致 Fusion 核取方塊外框在日間模式消失）
        self.assertNotIn('QLabel, QCheckBox, QRadioButton', light_ss)
        self.assertIn('QCheckBox, QRadioButton', dark_ss)

        # 模擬切換日間／夜間對狀態色塊與局部 QSS 的自動適配
        theme.apply(None, 'light')
        self.assertFalse(theme.is_dark())
        self.assertEqual(theme.adapt_bg('#fff2cc'), '#fff2cc')
        self.assertEqual(theme.adapt_fg('#00549e'), '#00549e')

        theme.apply(None, 'dark')
        self.assertTrue(theme.is_dark())
        self.assertNotEqual(theme.adapt_bg('#fff2cc'), '#fff2cc')
        self.assertNotEqual(theme.adapt_bg('#e8f4f8'), '#e8f4f8')
        self.assertNotEqual(theme.adapt_fg('#00549e'), '#00549e')
        qss_dark = theme.adapt_qss('QFrame{background:#ffffff; color:#333333; border:1px solid #d5dce6;}')
        self.assertNotIn('#ffffff', qss_dark)
        self.assertNotIn('#333333', qss_dark)
        # 恢復日間預設
        theme.apply(None, 'light')

    def test_parse_spans_captures_net_width_and_multi_span_titles_show_metrics(self):
        html = """
        <table>
          <tr><th>橋孔編號</th><th>結構型式</th><th>車道數</th><th>跨距(M)</th><th>淨寬(M)</th><th>全寬(M)</th></tr>
          <tr><td>S001</td><td>I型梁</td><td>2</td><td>15.5</td><td>8.5</td><td>9.5</td></tr>
          <tr><td>S002</td><td>I型梁</td><td>2</td><td>20</td><td>8.5</td><td>8.5</td></tr>
        </table>
        """
        spans = parse_spans(html)
        self.assertEqual(len(spans), 2)
        self.assertEqual(str(spans[0].length), '15.5')
        self.assertEqual(str(spans[0].net_width), '8.5')
        self.assertEqual(str(spans[0].full_width), '9.5')

        basic = {
            'spans': '2',
            'width_min': '8.5',
            'width_max': '8.5',
            'structures': [{
                'extended_id': '100',
                'spans': [
                    {'code': 'S001', 'length': '15.5', 'net_width': '8.5', 'full_width': '9.5'},
                    {'code': 'S002', 'length': '20', 'net_width': '8.5', 'full_width': '8.5'},
                ],
            }],
        }
        scan = {
            'header': {'橋梁名稱': '尺寸測試橋', '總橋孔數': '2', '檢測日期': '2025-06-01'},
            'rows': [
                _row('主梁', {'位置': 'S001', '編號': '1G1'}, '2 2 2 2', defects=[_defect('2 2 2 2', '裂縫', '修補', '1', '處', '1G1 裂縫')]),
                _row('主梁', {'位置': 'S002', '編號': '2G1'}, '1 _ _ _'),
                _row('伸縮縫', {'位置': '橋墩(P)', '編號': 'P001'}, '2 2 2 2', defects=[
                    _defect('2 2 2 2', '伸縮縫損壞', '更換', '5', '公尺', 'P1 伸縮縫破損'),
                    _defect('2 2 2 2', '漏水', '修補', '5', '公尺', 'P1 伸縮縫漏水'),
                ]),
            ],
        }
        plan = build_prior_plan(scan, basic=basic, mode='span')
        self.assertEqual([z.title for z in plan.zones], ['一、上構部分', '二、下構部分'])

        # 上構「第 1 跨 ～ 第 2 跨（上構）」只含非漏水伸縮縫（1 筆）
        upper_joint = next(g for g in plan.zones[0].groups if g.key == 'upper_spans_joint')
        self.assertEqual([b.display_name for b in upper_joint.blocks], ['伸縮縫'])
        self.assertEqual(len(upper_joint.blocks[0].entries), 1)
        self.assertIn('破損', upper_joint.blocks[0].entries[0].remark)

        # 第 1 跨淨寬與全寬不同：同時顯示「長度 15.5m｜淨寬 8.5m｜全寬 9.5m」；下構伸縮縫僅含漏水（1 筆）
        lower_s1 = next(g for g in plan.zones[1].groups if g.key == 'lower_span_1')
        self.assertIn('長度 15.5m', lower_s1.title)
        self.assertIn('淨寬 8.5m', lower_s1.title)
        self.assertIn('全寬 9.5m', lower_s1.title)
        self.assertEqual([b.display_name for b in lower_s1.blocks], ['主梁', '伸縮縫'])
        self.assertEqual(len(lower_s1.blocks[1].entries), 1)
        self.assertIn('漏水', lower_s1.blocks[1].entries[0].remark)

        # 第 2 跨淨寬與全寬皆為 8.5m：相同時只輸出一個（不重複印「淨寬 8.5m｜全寬 8.5m」），且無漏水伸縮縫
        lower_s2 = next(g for g in plan.zones[1].groups if g.key == 'lower_span_2')
        self.assertIn('長度 20m', lower_s2.title)
        self.assertIn('全寬 8.5m', lower_s2.title)
        self.assertNotIn('淨寬 8.5m', lower_s2.title)
        self.assertEqual([b.display_name for b in lower_s2.blocks], ['主梁'])

    def test_lower_abutment_and_span_exact_order_without_unable_merge(self):
        scan = {
            'header': {'橋梁名稱': '動線測試橋', '總橋孔數': '2', '檢測日期': '2025-06-01'},
            'rows': [
                # 下構橋頭側（故意反序，含 E=0 仍須照原版型與指定順序排列，不可出現無法檢測合併表）
                _row('防落設施', {'位置': '橋台(A)', '編號': 'A001'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋台(A)', '編號': 'A001'}, '_ 0 _ _', status='無法檢測'),
                _row('端牆', {'位置': '橋頭', '編號': 'A1-1'}, '1 _ _ _'),
                _row('橋台', {'位置': '橋頭', '編號': 'A001'}, '1 _ _ _'),
                _row('橋台基礎', {'位置': '橋頭', '編號': 'A001'}, '_ 0 _ _', status='無法檢測'),
                _row('翼牆／擋土牆', {'位置': '橋頭', '編號': 'A001'}, '1 _ _ _'),
                # 下構第 1 跨（故意反序）
                _row('底板', {'位置': 'S001'}, '1 _ _ _'),
                _row('頂板', {'位置': 'S001'}, '1 _ _ _'),
                _row('中隔板', {'位置': 'P001'}, '1 _ _ _'),
                _row('墩柱與帽梁', {'位置': 'P001'}, '1 _ _ _'),
                _row('支承／支承墊／阻尼裝置', {'位置': '橋墩(P)', '編號': 'P001'}, '_ 0 _ _', status='無法檢測'),
                _row('伸縮縫', {'位置': '橋墩(P)', '編號': 'P001'}, '2 2 2 2', defects=[_defect('2 2 2 2', '滲水', '修補', '1', '處', 'P1 滲水')]),
                _row('橋墩基礎', {'位置': 'P001'}, '_ 0 _ _', status='無法檢測'),
                _row('橋面板', {'位置': 'S001'}, '1 _ _ _'),
                _row('橫隔梁', {'位置': 'S001'}, '1 _ _ _'),
                _row('主梁', {'位置': 'S001'}, '1 _ _ _'),
                # 下構第 2 跨
                _row('主梁', {'位置': 'S002'}, '1 _ _ _'),
            ],
        }
        plan = build_prior_plan(scan, mode='span')
        lower = plan.zones[0]
        self.assertEqual(lower.title, '二、下構部分')
        head = lower.groups[0]
        self.assertEqual(
            [b.display_name for b in head.blocks],
            ['翼牆／擋土牆', '橋台基礎', '橋台', '端牆', '支承／支承墊／阻尼裝置', '防落設施'],
        )
        self.assertNotIn('無法檢測（E=0）', [b.display_name for b in head.blocks])

        s1 = lower.groups[1]
        self.assertEqual(
            [b.display_name for b in s1.blocks],
            ['主梁', '橫隔梁', '橋面板', '橋墩基礎', '伸縮縫',
             '支承／支承墊／阻尼裝置', '墩柱與帽梁', '中隔板', '頂板', '底板'],
        )

    def test_opinion_auto_detects_sidewalk_from_other_component_even_when_good(self):
        # 情境 A：「其他」構件在本期是「良好 D=1」（不在 pairs 中，只在 current_scan）
        guard_def = Defect(
            '本期', ('railing', '1'), '橋護欄', '整體', '2422', '其他損傷',
            {'d': '2', 'e': '4', 'r': '2', 'u': '2', 'deterioration': '其他損傷',
             'remark': '整體-L,R 護欄高度不足(20m)*2', 'amount': '40', 'unit': '公尺'},
            method_id='501',
        )
        river_def = Defect(
            '本期', ('river', '1'), '河道', '上游', '3323', '掏空',
            {'d': '3', 'e': '3', 'r': '2', 'u': '3', 'deterioration': '掏空',
             'remark': '上游 左岸護岸掏空(10m)', 'amount': '10', 'unit': '公尺'},
            method_id='502',
        )
        pairs = [Pair('新增', None, guard_def), Pair('新增', None, river_def)]
        current_scan = {
            'rows': [
                {'component': '其他', 'columns': {'設施類別': '緣石或人行道', '編號': '01'}, 'status': '良好', 'defects': []},
            ],
        }
        items = generate(pairs, Review().sync(pairs), {'道路等級': '鄉道'}, {}, current_scan=current_scan)
        self.assertIn('且現況有人行道', items[0].text)
        self.assertNotIn('【有／無】人行道', items[0].text)
        self.assertIn('有人行道', items[0].note)
        # 絕不影響河道標準文字的「【有／無】沖刷集中跡象」
        self.assertIn('【有／無】沖刷集中跡象', items[1].text)

        # 情境 B：無「人行道」時維持原本【有／無】人行道
        items_no = generate(pairs, Review().sync(pairs), {'道路等級': '鄉道'}, {}, current_scan={'rows': [
            {'component': '其他', 'columns': {'設施類別': '鋪面'}, 'status': '良好', 'defects': []},
        ]})
        self.assertIn('【有／無】人行道', items_no[0].text)
        self.assertFalse(detect_sidewalk([], [], {'rows': [{'component': '其他', 'columns': {'設施類別': '鋪面'}}]}))


if __name__ == '__main__':
    unittest.main()
