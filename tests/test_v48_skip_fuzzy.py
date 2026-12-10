"""v4.8.000.0 測試：「認可已完成（跳過①②）」漏填／空白輔助檢核 ＋ 最大化模糊比對機制。"""
import unittest

from bridgefill.core.matching import (
    Defect, KIND_MISSING, KIND_NEW, Pair, audit_current_defects, match, match_fuzzy,
)


def _defect(period, row, comp, label, deru, det, remark, loc='', method='持續追蹤', amount='1', unit='處', price='0',
            repaired=False, mid='', did=''):
    fields = {
        'd': deru[0:1], 'e': deru[1:2], 'r': deru[2:3], 'u': deru[3:4],
        'deterioration': det, 'd_location': loc, 'method': method,
        'amount': amount, 'unit': unit, 'price': price, 'remark': remark,
    }
    return Defect(period, row, comp, label, deru, det, fields, repaired, mid or f'm-{comp}-{remark[:4]}', did or f'd-{comp}-{remark[:4]}')


class SkipFixAuditAndFuzzyTest(unittest.TestCase):
    def test_audit_current_defects_detects_missing_and_allows_generic_zero_price(self):
        good = _defect('本期', ('girder', '1'), '主梁', 'S1/1G1', '2122', '混凝土裂縫', '1G1-1 混凝土裂縫(0.2mm*1m)',
                       loc='1G1-1', method='持續追蹤', amount='1', unit='公尺', price='0', mid='m1')
        bad = _defect('本期', ('abutment', '1'), '橋台', 'A1', '212', '', '',
                      loc='', method='', amount='0', unit='', price='', mid='m2')
        zero_paid = _defect('本期', ('deck', '1'), '橋面板', 'S1', '3223', '混凝土剝落', 'S1-1 混凝土剝落(1m*1m)',
                            loc='S1-1', method='混凝土修復，蜂窩及剝落修補', amount='1', unit='平方公尺', price='0', mid='m3')

        issues = audit_current_defects([Pair('沿用', current=good), Pair('新增', current=bad), Pair('新增', current=zero_paid)])
        self.assertEqual(len(issues), 2)
        self.assertEqual(issues[0].method_id, 'm2')
        joined = '、'.join(issues[0].missing)
        for expect in ('DERU 缺 U', '劣化類型空白', '損壞位置空白', '維修工法空白', '數量為 0', '單位空白', '單價空白', '備註空白'):
            self.assertIn(expect, joined)
        self.assertEqual(issues[1].method_id, 'm3')
        self.assertEqual(issues[1].missing, ['單價為 0'])

    def test_match_fuzzy_rescues_loose_same_row_and_cross_row_while_respecting_exclusives(self):
        # 1. 同構件列但位置寫法與字詞差異大（一般 match 可能拆成新增+漏建，fuzzy 應盡量配對）
        p1 = _defect('前期', ('girder', '1'), '主梁', 'S1/1G1', '2122', '混凝土表面龜裂', '1G1-南側 局部細微龜裂(1m)',
                     loc='1G1-南側', method='持續追蹤', amount='1', unit='公尺', did='p1')
        c1 = _defect('本期', ('girder', '1'), '主梁', 'S1/1G1', '2123', '混凝土結構裂縫', '整體 裂縫(0.3mm*2m)',
                     loc='整體', method='裂縫修補', amount='2', unit='公尺', mid='c1')

        # 2. 同構件跨列（前期建在 S1/1G2，本期外檢誤建在 S1/1G3，但樣態完全相同）
        p2 = _defect('前期', ('girder', '2'), '主梁', 'S1/1G2', '3223', '混凝土剝落', '1G2-中段 混凝土剝落鋼筋外露(1m*0.5m)',
                     loc='1G2-中段', method='混凝土修復', amount='0.5', unit='平方公尺', did='p2')
        c2 = _defect('本期', ('girder', '3'), '主梁', 'S1/1G3', '3223', '混凝土剝落', '1G3-中段 混凝土剝落鋼筋外露(1m*0.5m)',
                     loc='1G3-中段', method='混凝土修復', amount='0.5', unit='平方公尺', mid='c2')

        # 3. 真正的新增劣化（與前期完全無關）
        c3 = _defect('本期', ('railing', '1'), '橋護欄', 'A1', '2122', '護欄損傷', 'A1-L 護欄撞損(2m)',
                     loc='A1-L', method='護欄修補', amount='2', unit='公尺', mid='c3')

        # 4. 真正的疑似漏建（前期有，本期完全沒建）
        p4 = _defect('前期', ('bearing', '1'), '支承', 'P1', '3222', '支承位移', 'P1-1 支承偏移(2cm)',
                     loc='P1-1', method='持續追蹤', amount='1', unit='處', did='p4')

        res = match_fuzzy([p1, p2, p4], [c1, c2, c3])
        paired_ids = {(p.prior.der_id, p.current.method_id) for p in res.pairs if p.prior and p.current}
        self.assertIn(('p1', 'c1'), paired_ids)
        self.assertIn(('p2', 'c2'), paired_ids)
        new_ids = {p.current.method_id for p in res.pairs if p.kind == KIND_NEW and p.current}
        missing_ids = {p.prior.der_id for p in res.pairs if p.kind == KIND_MISSING and p.prior}
        self.assertEqual(new_ids, {'c3'})
        self.assertEqual(missing_ids, {'p4'})


if __name__ == '__main__':
    unittest.main()
