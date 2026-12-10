"""v5.8 新功能與 UX 測試：前後期並排比對檢核引擎、並排視窗、以及兩層式即時進度條（彈窗／頁面內嵌）。"""
import os
import time
import unittest

from bridgefill.core.matching import match_scans
from bridgefill.core.review import Review
from bridgefill.core.side_compare import (
    build_side_compare,
    format_position_label,
    position_sort_key,
    render_side_compare_html,
)


def _row(comp, label, form, cid, iid, columns, *, status='缺失', deru='2122', defects=None):
    return {
        'component': comp,
        'label': label,
        'keys': {'component_form': form, 'component_id': cid, 'inspect_id': iid, 'inventory_id': '22891'},
        'deru': deru,
        'status': status,
        'repair': '',
        'expected': len(defects or []),
        'columns': columns,
        'defects': defects or [],
        'ok': True,
    }


def _defect(der_id, method_id, deru, det, method, amount, unit, remark, *, repaired=False):
    return {
        'der_id': der_id,
        'method_id': method_id,
        'deru': deru,
        'status': '缺失',
        'deterioration': det,
        'repaired': repaired,
        'fields': {
            'deterioration': det,
            'method': method,
            'amount': amount,
            'unit': unit,
            'remark': remark,
            'd_location': '',
        },
    }


class SideCompareCoreTests(unittest.TestCase):
    def test_position_format_and_sort_order_a1_a2_p_s(self):
        self.assertEqual(format_position_label('引道路堤', {'位置': '橋頭'}), '橋頭(A1)')
        self.assertEqual(format_position_label('引道路堤', {'位置': '橋尾'}), '橋尾(A2)')
        self.assertEqual(format_position_label('橋台', {'位置': '橋頭', '編號': 'A001'}), '橋頭(A1)')
        self.assertEqual(format_position_label('橋台', {'位置': '橋尾', '編號': 'A002'}), '橋尾(A2)')
        self.assertEqual(format_position_label('伸縮縫', {'位置': '橋台(A)', '編號': 'A1'}), '橋頭(A1)')
        self.assertEqual(format_position_label('伸縮縫', {'位置': '橋墩(P)', '編號': 'P02'}), 'P2')
        self.assertEqual(format_position_label('主梁', {'位置': 'S01', '編號': 'G2'}), 'S1/G2')
        self.assertEqual(format_position_label('河道', {'河川名稱': '鹿場課幹線'}), '鹿場課幹線')

        raw_positions = ['S10', 'S2', 'P10', 'S1', '橋尾(A2)', 'P2', '橋頭(A1)', 'P1', '其他區']
        ordered = sorted(raw_positions, key=position_sort_key)
        self.assertEqual(ordered, ['橋頭(A1)', '橋尾(A2)', 'P1', 'P2', 'P10', 'S1', 'S2', 'S10', '其他區'])

    def test_build_and_render_side_compare_with_edits_and_diffs(self):
        prior_scan = {
            'header': {'橋梁名稱': '東新橋', '檢測日期': '2024-05-10'},
            'rows': [
                _row('伸縮縫', '位置：橋墩(P)｜編號：P1', 'expansion', '301', '100', {'位置': '橋墩(P)', '編號': 'P1'},
                     defects=[_defect('p3', 'm3', '2411', '伸縮縫間雜物堆積', '空氣壓縮機伸縮縫清除', '9', '公尺', 'P1 積土 (9m)')]),
                _row('伸縮縫', '位置：橋台(A)｜編號：A1', 'expansion', '300', '100', {'位置': '橋台(A)', '編號': 'A1'},
                     defects=[_defect('p2', 'm2', '2422', '漏水', '伸縮縫修復，填縫料更換', '9', '公尺', 'A1 滲水 (9m)', repaired=True)]),
                _row('引道路堤', '位置：橋尾', 'approach_bank', '102', '100', {'位置': '橋尾'},
                     defects=[_defect('p1', 'm1', '2122', '路面損傷', '瀝青混凝土鋪面', '45', '平方公尺', 'A2 沉陷 (9m*5m)')]),
                _row('橋台基礎', '位置：橋頭｜編號：A001', 'abutment_fund', '201', '100', {'位置': '橋頭', '編號': 'A001'},
                     status='無法檢測', deru='_0__', defects=[]),
            ],
        }
        current_scan = {
            'header': {'橋梁名稱': '東新橋', '檢測日期': '2026-06-01'},
            'rows': [
                _row('伸縮縫', '位置：橋墩(P)｜編號：P1', 'expansion', '301', '200', {'位置': '橋墩(P)', '編號': 'P1'},
                     defects=[_defect('c3', 'cm3', '2411', '伸縮縫間雜物堆積', '空氣壓縮機伸縮縫清除', '9', '公尺', 'P1 積土 (9m)')]),
                _row('引道路堤', '位置：橋尾', 'approach_bank', '102', '200', {'位置': '橋尾'},
                     defects=[
                         _defect('c1', 'cm1', '2122', '路面損傷', '瀝青混凝土鋪面', '45', '平方公尺', 'A2 沉陷 (9m*5m)'),
                         _defect('c_new', 'cm_new', '2122', '路面損傷', '瀝青混凝土鋪面', '6', '平方公尺', 'A2-0L AC破損 (3m*2m)'),
                     ]),
                _row('橋台基礎', '位置：橋頭｜編號：A001', 'abutment_fund', '201', '200', {'位置': '橋頭', '編號': 'A001'},
                     status='無法檢測', deru='_0__', defects=[]),
            ],
        }

        pairs = match_scans(prior_scan, current_scan).pairs
        review = Review('東新橋', '2026-06-01', '2024-05-10').sync(pairs)
        # 模擬使用者在 ① 修改本期 c1 的數量與 U 值（45 → 50，U=2 → U=3）
        target_pair = next(p for p in pairs if p.current and p.current.der_id == 'c1')
        review.set_edit(target_pair, {'amount': '50', 'u': '3'}, manual=True)

        model = build_side_compare(prior_scan, current_scan, pairs=pairs, review=review)

        # 驗證構件依官方順序排下去：引道路堤 → 橋台基礎 → 伸縮縫
        self.assertEqual([s.display_name for s in model.sections], ['引道路堤', '橋台基礎', '伸縮縫'])
        # 伸縮縫內位置依 橋頭(A1) → P1 排下去
        exp_sec = model.sections[2]
        self.assertEqual([r.position for r in exp_sec.prior_rows], ['橋頭(A1)', 'P1'])
        self.assertEqual(exp_sec.prior_rows[0].diff_status, 'repaired')
        self.assertEqual(exp_sec.current_rows[0].diff_status, 'same')

        # 引道路堤：一筆變動（套用修改後數量 50 與 U=3、u_delta=+1）、一筆新增
        bank_sec = model.sections[0]
        changed_row = next(r for r in bank_sec.current_rows if r.der_id == 'c1')
        added_row = next(r for r in bank_sec.current_rows if r.der_id == 'c_new')
        self.assertEqual(changed_row.amount, '50')
        self.assertEqual(changed_row.u, '3')
        self.assertEqual(changed_row.diff_status, 'changed')
        self.assertIn('amount', changed_row.diff_fields)
        self.assertIn('u', changed_row.diff_fields)
        self.assertEqual(changed_row.u_delta, 1)
        self.assertEqual(added_row.diff_status, 'added')

        # 橋台基礎：無法檢測（E=0）保留
        fund_sec = model.sections[1]
        self.assertEqual(fund_sec.prior_rows[0].row_kind, 'unable')
        self.assertEqual(fund_sec.prior_rows[0].e, '0')
        self.assertFalse(fund_sec.has_diff)

        # HTML 輸出檢核（含篩選與日間／夜間模式）
        html_all = render_side_compare_html(model, only_diff=False, show_good_unable=True, dark=False)
        self.assertIn('橋頭(A1)', html_all)
        self.assertIn('橋尾(A2)', html_all)
        self.assertIn('[新增]', html_all)
        self.assertIn('[已維修]', html_all)
        self.assertIn('橋台基礎', html_all)

        html_diff_only = render_side_compare_html(model, only_diff=True, show_good_unable=False, dark=True)
        self.assertNotIn('橋台基礎', html_diff_only)
        self.assertIn('引道路堤', html_diff_only)
        self.assertIn('前期無缺失', html_all)
        self.assertIn('本期無缺失（已維修）', html_all)

    def test_cosmetic_punctuation_and_brackets_marked_consistent(self):
        """問題 2：僅補句號「。」、改全半形括號或空白，應標註為一致（不亮變動）。"""
        prior_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2024-05-01'},
            'rows': [
                _row('鋼纜保護套管-吊材', 'S1/R01-1/R1-1H01', 'arch_susp_cover', '10', '100',
                     {'位置': 'S1/R01-1', '編號': 'R1-1H01'},
                     defects=[
                         _defect('p1', 'm1', '2122', '鋼纜保護套管劣化、龜裂、破損', '更換防水罩', '1', '處', '1H01下 防水罩破損(1處)'),
                         _defect('p2', 'm2', '2122', '其他損傷', '其他(清除植生)', '4', '處', 'A2-上下游 木本植物生長 (4處)'),
                         _defect('p3', 'm3', '2211', '其他損傷', '混凝土修復', '3', '平方公尺', 'A2-3 混凝土蜂窩 (3m*1m)'),
                     ]),
            ],
        }
        current_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2026-05-01'},
            'rows': [
                _row('鋼纜保護套管-吊材', 'S1/R01-1/R1-1H01', 'arch_susp_cover', '10', '200',
                     {'位置': 'S1/R01-1', '編號': 'R1-1H01'},
                     defects=[
                         _defect('c1', 'cm1', '2122', '鋼纜保護套管劣化、龜裂、破損', '更換防水罩', '1', '處', '1H01下 防水罩破損。（1處）'),
                         _defect('c2', 'cm2', '2122', '其他損傷', '其他(清除植生)', '34', '處', 'A2-上下游 木本植物生長。(34處)'),
                         _defect('c3', 'cm3', '2211', '其他損傷', '混凝土修復', '3', '平方公尺', 'A2-3 混凝土蜂窩。(1m*3m)'),
                     ]),
            ],
        }
        model = build_side_compare(prior_scan, current_scan)
        sec = model.sections[0]
        row1 = next(ar for ar in sec.aligned_rows if ar.right and ar.right.der_id == 'c1')
        row2 = next(ar for ar in sec.aligned_rows if ar.right and ar.right.der_id == 'c2')
        row3 = next(ar for ar in sec.aligned_rows if ar.right and ar.right.der_id == 'c3')
        self.assertEqual(row1.right.diff_status, 'same')
        self.assertEqual(row1.right.diff_fields, set())
        self.assertEqual(row3.right.diff_status, 'same')
        self.assertEqual(row3.right.diff_fields, set())
        self.assertEqual(row2.right.diff_status, 'changed')
        self.assertIn('amount', row2.right.diff_fields)
        self.assertIn('remark', row2.right.diff_fields)
        html_out = render_side_compare_html(model)
        self.assertIn('border:1px solid', html_out)

    def test_fuzzy_alignment_keeps_same_defect_on_same_row_and_pads_missing(self):
        """問題 3 & 4：同構件多筆劣化順序顛倒時仍對齊於同一列，新增／漏建補齊對側佔位格。"""
        prior_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2024-05-01'},
            'rows': [
                _row('其他', '照明設施', 'others', '50', '100', {'設施類別': '照明設施'},
                     defects=[
                         _defect('p_base', 'mb', '3222', '標誌架及照明設施基座或錨碇部位損傷', '油漆', '4', '處', 'S1-L,R 路燈基座鏽蝕 (4處)'),
                         _defect('p_cap', 'mc', '2122', '照明設施燈箱蓋遺失', '例行養護', '1', '式', 'S1-L,R 路燈燈蓋脫落或遺失 (13處)'),
                     ]),
            ],
        }
        current_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2026-05-01'},
            'rows': [
                _row('其他', '照明設施', 'others', '50', '200', {'設施類別': '照明設施'},
                     defects=[
                         _defect('c_cap', 'cmc', '2122', '照明設施燈箱蓋遺失', '例行養護', '1', '式', 'S1-L,R 燈蓋遺失。(13處)'),
                         _defect('c_base', 'cmb', '3222', '標誌架及照明設施損傷', '油漆', '10', '處', 'S1-L,R 路燈基座銹蝕。(10處)'),
                         _defect('c_extra', 'cme', '2111', '其他損傷', '清潔', '1', '式', 'S1 新增積土'),
                     ]),
            ],
        }
        # 故意傳入空 pairs，驗證純文字模糊匹配也能把兩組對應劣化排在同一水平列，並為新增補上前期無缺失
        model = build_side_compare(prior_scan, current_scan, pairs=[])
        sec = model.sections[0]
        self.assertEqual(len(sec.aligned_rows), 3)
        by_right = {ar.right.der_id: ar for ar in sec.aligned_rows if ar.right}
        self.assertEqual(by_right['c_cap'].left.der_id, 'p_cap')
        self.assertEqual(by_right['c_base'].left.der_id, 'p_base')
        self.assertIsNone(by_right['c_extra'].left)
        html_out = render_side_compare_html(model)
        self.assertIn('前期無缺失', html_out)
        # c_cap 與 p_cap 數量 1 式且括號 (13處) 一致，僅去贅字規則寫法差異 → 應標記為一致
        self.assertEqual(by_right['c_cap'].right.diff_status, 'same')
        self.assertEqual(by_right['c_cap'].right.diff_fields, set())

    def test_same_amount_rule_reworded_remark_not_counted_as_diff(self):
        """數量與單位一致，僅因規則修正寫法（去構件贅字、標準化 (1式)、同義詞等）不列入差異；數量或幾何／處數改變仍標註差異。"""
        prior_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2025-06-18'},
            'rows': [
                _row('橋台', '位置：橋頭｜編號：A001', 'abutment', '1', '100', {'位置': '橋頭', '編號': 'A001'},
                     defects=[
                         _defect('p1', 'mp1', '2411', '其他損傷', '持續追蹤', '1', '式', 'A1 表面龜裂(0.3mm*0.9)@30cm'),
                     ]),
                _row('橋台', '位置：橋尾｜編號：A002', 'abutment', '2', '100', {'位置': '橋尾', '編號': 'A002'},
                     defects=[
                         _defect('p2', 'mp2', '3122', '混凝土剝落、破碎、鋼筋外露、銹蝕', '混凝土修復，鋼筋銹蝕處理，水刀鑿除',
                                 '0.75', '平方公尺', 'A2 橋台背牆 混凝土破損鋼筋外露(1.5m*0.5m)'),
                     ]),
                _row('引道路堤', '位置：橋頭', 'approach_bank', '3', '100', {'位置': '橋頭'},
                     defects=[
                         _defect('p3', 'mp3', '2211', '路面損傷', '瀝青混凝土鋪面', '100', '平方公尺', 'A1 引道路堤老化(10m*10m)'),
                     ]),
                _row('其他', '設施類別：照明設施', 'other', '4', '100', {'設施類別': '照明設施'},
                     defects=[
                         _defect('p4', 'mp4', '2122', '照明設施燈箱蓋遺失', '例行養護', '1', '式', 'S1-L,R 路燈燈蓋脫落或遺失(13處)'),
                         _defect('p5', 'mp5', '2122', '其他損傷', '混凝土修復', '4', '平方公尺', 'A1 混凝土剝落(1m*4m)'),
                     ]),
            ],
        }
        current_scan = {
            'header': {'橋梁名稱': '興同橋', '檢測日期': '2026-11-30'},
            'rows': [
                _row('橋台', '位置：橋頭｜編號：A001', 'abutment', '1', '200', {'位置': '橋頭', '編號': 'A001'},
                     defects=[
                         # 數量 1 式一致，僅寫法改為 (1式)；維修工法漏填（空白）仍應標註 method 變動，但 remark 不應標註
                         _defect('c1', 'mc1', '2411', '其他損傷', '', '1', '式', 'A1 表面龜裂。(1式)'),
                     ]),
                _row('橋台', '位置：橋尾｜編號：A002', 'abutment', '2', '200', {'位置': '橋尾', '編號': 'A002'},
                     defects=[
                         # 數量 0.75 平方公尺一致，去「橋台背牆」＋尺寸對調 → 整列應為一致
                         _defect('c2', 'mc2', '3122', '混凝土剝落、破碎、鋼筋外露、銹蝕', '混凝土修復，鋼筋銹蝕處理，水刀鑿除',
                                 '0.75', '平方公尺', 'A2 混凝土破損鋼筋外露。(0.5m*1.5m)'),
                     ]),
                _row('引道路堤', '位置：橋頭', 'approach_bank', '3', '200', {'位置': '橋頭'},
                     defects=[
                         # 數量 100 → 50 改變 → amount 與 remark 都必須標註差異
                         _defect('c3', 'mc3', '2211', '路面損傷', '瀝青混凝土鋪面', '50', '平方公尺', 'A1 表面剝離。(5m*10m)'),
                     ]),
                _row('其他', '設施類別：照明設施', 'other', '4', '200', {'設施類別': '照明設施'},
                     defects=[
                         # 數量皆 1 式，但括號內 13處 → 10處 實質改變 → remark 仍須標註差異
                         _defect('c4', 'mc4', '2122', '照明設施燈箱蓋遺失', '例行養護', '1', '式', 'S1-L,R 燈蓋遺失。(10處)'),
                         # 面積皆 4 平方公尺，但幾何形狀 1m*4m → 2m*2m 實質改變 → remark 仍須標註差異
                         _defect('c5', 'mc5', '2122', '其他損傷', '混凝土修復', '4', '平方公尺', 'A1 混凝土剝落。(2m*2m)'),
                     ]),
            ],
        }
        model = build_side_compare(prior_scan, current_scan)
        by_cid = {r.der_id: r for s in model.sections for r in s.current_rows if r.der_id}

        # c2：數量 0.75 平方公尺一致＋僅去贅字與長寬對調 → 完全一致
        self.assertEqual(by_cid['c2'].diff_status, 'same')
        self.assertEqual(by_cid['c2'].diff_fields, set())

        # c1：數量 1 式一致，remark 不標差異，但維修工法變空白仍標 method 差異
        self.assertEqual(by_cid['c1'].diff_status, 'changed')
        self.assertIn('method', by_cid['c1'].diff_fields)
        self.assertNotIn('remark', by_cid['c1'].diff_fields)

        # c3：數量 100 → 50 改變 → amount 與 remark 皆標差異
        self.assertIn('amount', by_cid['c3'].diff_fields)
        self.assertIn('remark', by_cid['c3'].diff_fields)

        # c4（13處→10處）與 c5（1m*4m→2m*2m）實質幾何／處數改變 → remark 皆維持標註差異
        self.assertIn('remark', by_cid['c4'].diff_fields)
        self.assertIn('remark', by_cid['c5'].diff_fields)


class PriorImportMappedTests(unittest.TestCase):
    """問題 5：導入前期總表自選欄位與連結匹配（ID對ID、橋名對橋名）測試。"""

    def test_inspect_suggest_and_mapped_import(self):
        import tempfile
        from pathlib import Path
        from openpyxl import Workbook, load_workbook
        from bridgefill.core.list_template import (
            import_prior_mapped,
            inspect_excel_sheets,
            suggest_column_mapping,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            # 建立前期總表
            prior_xlsx = tmp_p / '114前期總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '13.莿桐'
            ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '下橋路徑(ABCD)', '本期梁下淨高(m)', '114年新增劣化\n(U=2)'])
            ws.append([1, 22455, 'YL-01', '福德橋-647', 'D', 3.5, '舊年度新增不應自動帶入'])
            ws.append([2, 22891, 'YL-02', '東新橋', 'C\nA1上游側', 4.2, '舊年度新增'])
            wb.save(prior_xlsx)

            info = inspect_excel_sheets(prior_xlsx)
            self.assertEqual(info['sheets'], ['13.莿桐'])
            target_heads = ['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '下橋路徑(ABCD)', '前期梁下淨高(m)', '115年新增劣化\n(U=2)', '自訂欄位A']
            sug = suggest_column_mapping(target_heads, info['all_headers'])
            self.assertEqual(sug['二代系統ID'], '二代系統ID')
            self.assertEqual(sug['橋梁名稱'], '橋梁名稱')
            self.assertEqual(sug['前期梁下淨高(m)'], '本期梁下淨高(m)')
            self.assertEqual(sug['115年新增劣化\n(U=2)'], '')

            # 建立已填入兩座橋基本清單的新年度目標總表（其中一座已有下橋路徑不應被蓋掉）
            target_xlsx = tmp_p / '115目標總表.xlsx'
            tb = Workbook()
            tws = tb.active
            tws.title = '13.莿桐'
            tws.append(target_heads)
            tws.append([1, 22455, '', '福德橋-647', '保留新填值', None, None, None])
            tws.append([2, '', '', '東新橋', None, None, None, None])
            tb.save(target_xlsx)

            out_xlsx = tmp_p / '115完成總表.xlsx'
            col_map = {
                '二代系統ID': '二代系統ID',
                '橋梁編號': '橋梁編號',
                '橋梁名稱': '橋梁名稱',
                '下橋路徑(ABCD)': '下橋路徑(ABCD)',
                '前期梁下淨高(m)': '本期梁下淨高(m)',
            }
            report = import_prior_mapped(
                prior_xlsx, out_xlsx, target_heads, col_map,
                target_template_path=target_xlsx, selected_sheets=['13.莿桐'],
                match_keys=('二代系統ID', '橋梁名稱'), year=115, overwrite_existing=False,
            )
            self.assertTrue(any('匹配 2 座' in line for line in report))
            res_wb = load_workbook(out_xlsx, data_only=True)
            rws = res_wb['13.莿桐']
            # 第 1 座：以 ID 匹配，原有下橋路徑保留、補齊橋梁編號與前期淨高 3.5
            self.assertEqual(rws.cell(2, 3).value, 'YL-01')
            self.assertEqual(rws.cell(2, 5).value, '保留新填值')
            self.assertEqual(float(rws.cell(2, 6).value), 3.5)
            # 第 2 座：ID 原為空白，改以橋梁名稱匹配成功，補齊 ID 22891、下橋路徑與前期淨高 4.2
            self.assertEqual(int(rws.cell(3, 2).value), 22891)
            self.assertIn('A1上游側', str(rws.cell(3, 5).value))
            self.assertEqual(float(rws.cell(3, 6).value), 4.2)
            res_wb.close()


class ProgressUiAndDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_busy_progress_dialog_and_run_with_progress(self):
        from bridgefill.ui.progress_ui import BusyProgressDialog, InlineProgressBanner, run_with_progress

        cancelled = []
        with BusyProgressDialog(None, '測試任務', '步驟準備中…', total=2, on_cancel=lambda: cancelled.append(True)) as dlg:
            dlg.set_step('步驟 1', 1, 2, detail='處理中')
            self.assertEqual(dlg.bar.value(), 1)
            self.assertEqual(dlg.bar.maximum(), 2)
            dlg.cancel_btn.click()
            self.assertTrue(cancelled)

        def slow_ok(x):
            time.sleep(0.05)
            return x * 3

        self.assertEqual(run_with_progress(None, '背景讀取', '讀取中…', slow_ok, 7), 21)

        def slow_fail():
            time.sleep(0.03)
            raise RuntimeError('模擬連線失敗')

        with self.assertRaisesRegex(RuntimeError, '模擬連線失敗'):
            run_with_progress(None, '背景讀取', '讀取中…', slow_fail)

        banner = InlineProgressBanner()
        banner.start('掃描中…', total=5)
        self.assertFalse(banner.isHidden())
        banner.update_progress('掃描 3/5', current=3, total=5)
        self.assertEqual(banner.bar.value(), 3)
        banner.finish()
        self.assertTrue(banner.isHidden())
        banner.deleteLater()

    def test_side_compare_dialog_renders_and_filters(self):
        from bridgefill.ui.side_compare_dialog import SideCompareDialog

        prior_scan = {
            'header': {'橋梁名稱': '測試橋', '檢測日期': '2024-01-01'},
            'rows': [_row('引道路堤', '橋頭', 'approach_bank', '1', '10', {'位置': '橋頭'}, status='良好', deru='1___')],
        }
        current_scan = {
            'header': {'橋梁名稱': '測試橋', '檢測日期': '2026-01-01'},
            'rows': [_row('引道路堤', '橋頭', 'approach_bank', '1', '20', {'位置': '橋頭'}, status='良好', deru='1___')],
        }
        model = build_side_compare(prior_scan, current_scan)
        dlg = SideCompareDialog(None, model, source_mode='file')
        self.assertIn('測試橋', dlg.windowTitle())
        self.assertIn('橋頭(A1)', dlg.browser.toHtml())
        dlg.only_diff_cb.setChecked(True)
        self.assertIn('沒有符合目前篩選條件', dlg.browser.toPlainText())
        dlg.close()
        dlg.deleteLater()

    def test_mode_slider_switch_and_embedded_compare_widget(self):
        """滑軌式切換開關與主視窗內嵌 SideCompareWidget 測試。"""
        from bridgefill.ui.side_compare_dialog import ModeSliderSwitch, SideCompareWidget

        events = []
        sw = ModeSliderSwitch('填報作業', '並排檢核')
        sw.modeChanged.connect(events.append)
        self.assertEqual(sw.current_index(), 0)
        sw.set_index(1, animate=False, emit=True)
        self.assertEqual(sw.current_index(), 1)
        self.assertEqual(events, [1])
        sw.set_index(0, animate=False, emit=True)
        self.assertEqual(events, [1, 0])
        sw.deleteLater()

        w = SideCompareWidget(None, None, embedded=True)
        self.assertIsNotNone(w.back_btn)
        self.assertFalse(w.export_btn.isEnabled())
        self.assertIn('尚未載入', w.browser.toPlainText())
        w.deleteLater()

    def test_side_compare_photo_click_uses_popup_and_review_card_has_popup_check(self):
        """問題 1：並排檢核點擊 [照片] 觸發彈窗預覽，① 核對缺失亦有「彈窗顯示」勾選框。"""
        from PySide6.QtCore import QUrl
        from bridgefill.ui.review_card import ReviewCard
        from bridgefill.ui.side_compare_dialog import SideCompareDialog

        card = ReviewCard()
        self.assertIn('popup', card.photo_checks)
        self.assertFalse(card.photo_checks['popup'].isChecked())
        card.deleteLater()

        called = []

        class _DummyMain:
            def open_photo_popup(self, mode, **kwargs):
                called.append((mode, kwargs))

            def log(self, _msg):
                pass

        prior_scan = {
            'header': {'橋梁名稱': '測試橋', '檢測日期': '2024-01-01'},
            'rows': [_row('橋台', '橋頭', 'abutment', '1', '10', {'位置': '橋頭'},
                          defects=[_defect('p1', 'm1', '2122', '裂縫', '修補', '1', '處', 'A1 裂縫')])],
        }
        current_scan = {
            'header': {'橋梁名稱': '測試橋', '檢測日期': '2026-01-01'},
            'rows': [_row('橋台', '橋頭', 'abutment', '1', '20', {'位置': '橋頭'},
                          defects=[_defect('c1', 'cm1', '2122', '裂縫', '修補', '1', '處', 'A1 裂縫。')])],
        }
        model = build_side_compare(prior_scan, current_scan)
        dlg = SideCompareDialog(None, model, source_mode='file')
        dlg.main_window = _DummyMain()
        dlg._on_anchor_clicked(QUrl('photo://current?p=https%3A%2F%2Fexample.com%2Fp&c=https%3A%2F%2Fexample.com%2Fc&t=A1'))
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], 'current')
        self.assertEqual(called[0][1]['prior_url'], 'https://example.com/p')
        self.assertEqual(called[0][1]['current_url'], 'https://example.com/c')
        dlg.close()
        dlg.deleteLater()


if __name__ == '__main__':
    unittest.main()


class GoodToDefectSamePositionTests(unittest.TestCase):
    """6.3.003：前期良好、本期同位置新增劣化 → 同一列對齊，不再出現「前期無缺失」＋「本期無缺失（疑似漏建）」重複列。"""

    def test_good_prior_and_new_defect_share_one_row(self):
        from bridgefill.core.side_compare import CompareRow, _align_section_rows
        prior = [CompareRow(position='S1/1G2', d='1', row_kind='good'),
                 CompareRow(position='S1/1G3', d='1', row_kind='good')]
        current = [CompareRow(position='S1/1G2', d='2', e='1', r='1', u='1', deterioration='塗裝劣化',
                              remark='[新增] 1G2 螺栓群塗裝剝落', row_kind='defect'),
                   CompareRow(position='S1/1G3', d='1', row_kind='good')]
        aligned = _align_section_rows(prior, current, {})
        self.assertEqual(len(aligned), 2)
        first = aligned[0]
        self.assertEqual((first.left.position, first.left.row_kind), ('S1/1G2', 'good'))
        self.assertEqual((first.right.position, first.right.diff_status), ('S1/1G2', 'added'))
        self.assertTrue(all(ar.left is not None and ar.right is not None for ar in aligned))

    def test_defect_prior_and_good_current_share_one_row(self):
        from bridgefill.core.side_compare import CompareRow, _align_section_rows
        prior = [CompareRow(position='A1', d='2', e='2', r='1', u='2', deterioration='裂縫', remark='裂縫', row_kind='defect')]
        current = [CompareRow(position='A1', d='1', row_kind='good')]
        aligned = _align_section_rows(prior, current, {})
        self.assertEqual(len(aligned), 1)
        self.assertEqual(aligned[0].left.diff_status, 'removed')
