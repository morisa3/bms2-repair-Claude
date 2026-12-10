"""v5.0.000.0 現場檢測優化版「建立前期資料(不分跨)／建立前期資料(分跨)」完整測試。"""
from pathlib import Path
import tempfile
import unittest

from docx import Document
from openpyxl import load_workbook

from bridgefill.core.prior_sheet import (
    build_prior_plan, check_mode_compatibility, classify_row_zone, detect_multi_span,
    PdfConvertError, export_prior_docx, export_prior_pdf, load_access_lookup_from_excel,
    load_access_lookup_from_google, lookup_access_for_scan,
)
from bridgefill.core.scheduler import display_township, load_list_bridges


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
        'fields': {
            'deterioration': det,
            'method': method,
            'amount': amt,
            'unit': unit,
            'remark': remark,
        },
    }


def _single_span_longmen():
    """比照使用者提供之單跨橋梁（龍門橋）。"""
    return {
        'header': {
            '橋梁名稱': '龍門橋', '橋梁編號': '13-030', '管理機關': '南投縣政府', '轄下機關': '集集鎮公所',
            '竣工年月': '60年 8月', '所在縣市': '南投縣', '所在鄉區': '集集',
            '參考地標': '戰基處(152支線53K+250左1250M)', '道路等級': '農路', '路線': '農投集2',
            '里程樁號': '無K+無M ～無K+無M', '橋梁總長': '8.1M', '橋梁淨寬': '4.6M',
            '總橋孔數': '1', '結構型式': '板橋', '檢測日期': '2024-10-12',
            '檢測單位': '劦盛工程顧問有限公司', '單位主管': '顏宏宇',
            '檢測員': '王大明',  # 必須被排除，絕不輸出
            '檢測員意見': '1.A2引道護欄缺口，建議增設護欄。橋下淨高4.9M。',
            '近端定義': '其他', '是否疑似鹽害橋梁': '否', '有無沖刷現象': '無',
            '沖刷位置/備註': '', '橋下有無堆放雜物': '否',
        },
        'rows': [
            # 故意打亂順序輸入，驗證輸出嚴格依上下構順序重排
            _row('橋面板', {'位置': 'S001', '上/下層': ''}, '2 3 2 2', defects=[
                _defect('2 3 2 2', '滲水、白華', '混凝土修復，白華修補，水刀鑿除', '40', '平方公尺', 'S1-All 滲水及白華 (8m*5m)'),
            ]),
            _row('橋台', {'位置': '橋頭', '編號': 'A001'}, '2 2 1 1', defects=[
                _defect('2 2 1 1', '其他損傷', '混凝土修復', '15', '平方公尺', 'A1 沖蝕 (5m*3m)'),
            ]),
            _row('橋台基礎', {'位置': '橋頭', '編號': 'A001'}, '_ 0 _ _', status='無法檢測'),
            _row('其他', {'類別': '鋪面', '編號': '08'}, '2 1 1 1', defects=[
                _defect('2 1 1 1', '土砂淤積', '其他(清除植生)', '1', '式', 'S1-L,R 積土'),
            ]),
            _row('引道路堤', {'位置': '橋頭'}, '1 _ _ _', status='良好'),
            _row('橋護欄', {'護欄材質': '混凝土'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '其他損傷', '護欄加高', '16', '公尺', 'S1-All 高度不足(8m)*2'),
            ]),
            _row('引道路堤護欄', {'位置': '橋尾'}, '3 2 2 2', defects=[
                _defect('3 2 2 2', '其他損傷', '混凝土護欄修復', '3', '公尺', 'A2-R 缺口 (3m)'),
            ]),
            _row('引道路堤保護措施', {'位置': '橋頭'}, '2 2 2 2', defects=[
                _defect('2 2 2 2', '其他損傷', '混凝土修復', '6', '平方公尺', 'A1-上下游 沖蝕'),
            ]),
            _row('河道', {'河川名稱': '濁水溪支流'}, '2 2 2 2', defects=[
                _defect('2 2 2 2', '河道沖淤或變遷', '建議持續觀測', '1', '式', 'S1-上下游 淤積'),
            ]),
            _row('護床工', {'保護設施型式': '多階跌水工'}, '1 _ _ _', status='良好'),
            _row('伸縮縫', {'位置': '橋台(A)', '編號': '001'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '漏水', '伸縮縫修復，填縫料更換', '5', '公尺', 'A1 滲水 (5m)'),
            ]),
            _row('支承／支承墊／阻尼裝置', {'位置': '橋台(A)', '編號': '001'}, '_ 0 _ _', status='無法檢測'),
        ],
    }


def _multi_span_meinan():
    """比照使用者提供之 3 跨特殊拱橋（梅南橋）。"""
    return {
        'header': {
            '橋梁名稱': '梅南橋', '橋梁編號': '10-069SA', '管理機關': '雲林縣政府', '轄下機關': '雲林縣政府',
            '竣工年月': '99年 5月', '所在縣市': '雲林縣', '所在鄉區': '斗六',
            '參考地標': '斗六市梅堤路165號', '道路等級': '鄉道', '路線': '雲213線',
            '里程樁號': '3 K+468M ～ 3K+583M', '橋梁總長': '115M', '橋梁淨寬': '14M',
            '總橋孔數': '3', '結構型式': '梁式橋, 拱橋', '檢測日期': '2026-11-24',
            '檢測單位': '劦盛工程顧問有限公司', '單位主管': '宋昌國',
            '檢測員': '王測試',
            '檢測員意見': '1.河道兩側植生淤積。橋下淨高: P1=2.6m P2=2.8m',
            '近端定義': '里程樁號較小端', '是否疑似鹽害橋梁': '否', '有無沖刷現象': '無',
            '橋下有無堆放雜物': '否',
        },
        'rows': [
            # 橋頭側
            _row('橋台', {'位置': '橋頭', '編號': 'A001'}, '3 1 2 2', defects=[
                _defect('3 1 2 2', '混凝土結構裂縫', '混凝土修復', '5', '公尺', 'A1 G3~G5梁底 混凝土裂縫'),
            ]),
            _row('引道路堤護欄', {'位置': '橋頭'}, '1 _ _ _', status='良好'),
            _row('伸縮縫', {'位置': '橋台(A)', '編號': 'A001'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '漏水', '伸縮縫修復', '14', '公尺', 'A1 滲水(14m)'),
            ]),
            _row('橋台基礎', {'位置': '橋頭', '編號': 'A001'}, '_ 0 _ _', status='無法檢測'),
            # 橋尾側
            _row('橋台', {'位置': '橋尾', '編號': 'A002'}, '3 1 2 2', defects=[
                _defect('3 1 2 2', '混凝土結構裂縫', '混凝土修復', '5', '公尺', 'A2 G5底 混凝土裂縫'),
            ]),
            _row('伸縮縫', {'位置': '橋台(A)', '編號': 'A002'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '漏水', '伸縮縫修復', '15', '公尺', 'A2 漏水(15m)'),
            ]),
            # 整體構件
            _row('河道', {'河川名稱': '梅林溪'}, '2 2 2 2', defects=[
                _defect('2 2 2 2', '河道沖淤或變遷', '持續追蹤', '1', '式', '整體-上下游 淤積'),
            ]),
            _row('橋梁排水設施', {'排水孔數量': '36'}, '1 _ _ _', status='良好'),
            _row('橋護欄', {'護欄材質': '金屬'}, '2 1 2 2', defects=[
                _defect('2 1 2 2', '混凝土剝落', '混凝土修補', '4', '處', 'S2 剝落'),
            ]),
            _row('護床工', {'保護設施型式': '蛇籠'}, '1 _ _ _', status='良好'),
            _row('其他', {'類別': '緣石或人行道', '編號': '2.5/0.2'}, '2 1 2 2', defects=[
                _defect('2 1 2 2', '人行道舖面損壞', '人行道面層復設', '4', '平方公尺', 'S2 鋪面損壞'),
            ]),
            # 第 1 跨 (S001 + P001)
            _row('主梁', {'位置': 'S001', '編號': '1G1'}, '2 1 2 2', defects=[
                _defect('2 1 2 2', '混凝土剝落', '混凝土修復', '3', '處', '1G1 剝落'),
            ]),
            _row('墩柱與帽梁', {'位置': 'P001', '編號': 'P01-1'}, '3 1 2 3', defects=[
                _defect('3 1 2 3', '混凝土結構裂縫', '混凝土修復', '5', '公尺', 'P1-1背 裂縫'),
            ]),
            _row('伸縮縫', {'位置': '橋墩(P)', '編號': 'P001'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '漏水', '伸縮縫修復', '15', '公尺', 'P1 漏水'),
            ]),
            # 第 2 跨 (S002 含特殊拱橋構件 + P002)
            _row('拱肋(拱圈)', {'位置': 'S002', '編號': '2ARC-1'}, '2 2 1 1', defects=[
                _defect('2 2 1 1', '塗裝劣化、生銹或腐蝕', '防蝕塗裝', '60', '平方公尺', 'S2-L 塗裝剝落'),
            ]),
            _row('立柱', {'位置': 'S002', '拱肋(拱圈)': '2ARC-1', '編號': '2LINE1-2'}, '2 1 2 2', defects=[
                _defect('2 1 2 2', '其他損傷', '防蝕塗裝', '4', '平方公尺', 'S2-L2 塗裝剝落'),
            ]),
            _row('橫桿', {'位置': 'S002', '編號': 'R2-01'}, '1 _ _ _', status='良好'),
            _row('主梁', {'位置': 'S002', '編號': '2G1'}, '2 1 2 2', defects=[
                _defect('2 1 2 2', '塗裝劣化', '防蝕塗裝', '10', '平方公尺', '2G1 剝落'),
            ]),
            _row('橋墩基礎', {'位置': 'P002', '編號': 'P02-1'}, '_ 0 _ _', status='無法檢測'),
            _row('伸縮縫', {'位置': '橋墩(P)', '編號': 'P002'}, '2 4 2 2', defects=[
                _defect('2 4 2 2', '漏水', '伸縮縫修復', '15', '公尺', 'P2 漏水'),
            ]),
            # 第 3 跨 (S003)
            _row('橋面板', {'位置': 'S003', '上/下層': ''}, '2 2 2 2', defects=[
                _defect('2 2 2 2', '滲水、白華', '混凝土修復', '10', '處', 'S3 滲水及白華'),
            ]),
        ],
    }


class PriorSheetV5Tests(unittest.TestCase):
    def test_single_span_upper_lower_exact_order(self):
        scan = _single_span_longmen()
        is_multi, count = detect_multi_span(scan)
        self.assertFalse(is_multi)
        self.assertEqual(count, 1)

        for mode in ('flat', 'span'):
            plan = build_prior_plan(scan, mode=mode)
            self.assertEqual(len(plan.zones), 1)
            self.assertEqual(plan.zones[0].title, '')
            groups = plan.zones[0].groups
            self.assertEqual([g.key for g in groups], ['upper', 'lower'])
            # v5.6：伸縮縫僅漏水／滲水歸下構，所有構件維持原本標準表格版型不合併「無法檢測（E=0）」
            self.assertEqual(
                [b.display_name for b in groups[0].blocks],
                ['引道路堤', '引道路堤護欄', '引道路堤保護措施', '橋護欄', '河道', '護床工', '其他'],
            )
            self.assertEqual(
                [b.display_name for b in groups[1].blocks],
                ['橋台基礎', '橋台', '支承／支承墊／阻尼裝置', '橋面板', '伸縮縫'],
            )

    def test_multi_span_split_order_and_special_arch_in_upper(self):
        scan = _multi_span_meinan()
        is_multi, count = detect_multi_span(scan)
        self.assertTrue(is_multi)
        self.assertEqual(count, 3)

        # v5.6 分跨模式：一、上構部分（橋頭側 → 橋尾側 → 整體構件 → 第2跨特殊橋上構）→ 二、下構部分（橋頭側 → 第1~3跨 → 橋尾側）
        plan = build_prior_plan(scan, mode='span')
        self.assertEqual([z.title for z in plan.zones], ['一、上構部分', '二、下構部分'])

        upper_zone, lower_zone = plan.zones[0], plan.zones[1]
        # 6.8.003：A1／A2 伸縮縫只有漏水 → 歸下構；橋尾側上構沒有其他構件，不再出現「橋尾側（上構）」
        self.assertEqual(
            [g.key for g in upper_zone.groups],
            ['upper_head', 'upper_overall', 'upper_span_2'],
        )
        self.assertEqual([b.display_name for b in upper_zone.groups[0].blocks], ['引道路堤護欄'])
        self.assertEqual(
            [b.display_name for b in upper_zone.groups[1].blocks],
            ['橋梁排水設施', '橋護欄', '河道', '護床工', '其他'],
        )
        # 第 2 跨上構：伸縮縫為純漏水已歸下構，僅留特殊拱橋構件（立柱 → 拱肋 → 橫桿）
        self.assertEqual([b.display_name for b in upper_zone.groups[2].blocks], ['立柱', '拱肋', '橫桿'])

        self.assertEqual(
            [g.key for g in lower_zone.groups],
            ['lower_head', 'lower_span_1', 'lower_span_2', 'lower_span_3', 'lower_tail'],
        )
        # 橋頭側下構：橋台基礎 → 橋台 → 伸縮縫（A1 漏水）
        self.assertEqual([b.display_name for b in lower_zone.groups[0].blocks], ['橋台基礎', '橋台', '伸縮縫'])
        # 第 1 跨下構：主梁 → 伸縮縫（漏水） → 墩柱與帽梁
        self.assertEqual(
            [b.display_name for b in lower_zone.groups[1].blocks],
            ['主梁', '伸縮縫', '墩柱與帽梁'],
        )
        # 第 2 跨下構：主梁 → 橋墩基礎 → 伸縮縫（漏水）
        self.assertEqual(
            [b.display_name for b in lower_zone.groups[2].blocks],
            ['主梁', '橋墩基礎', '伸縮縫'],
        )
        # 橋尾側下構：橋台 → 伸縮縫（A2 漏水）
        self.assertEqual([b.display_name for b in lower_zone.groups[4].blocks], ['橋台', '伸縮縫'])

        # 不分跨模式：單一區段，含 1.1 特殊橋構件放上構
        flat_plan = build_prior_plan(scan, mode='flat')
        self.assertEqual(len(flat_plan.zones), 1)
        self.assertEqual([g.key for g in flat_plan.zones[0].groups], ['upper', 'upper_special', 'lower'])
        self.assertEqual([b.display_name for b in flat_plan.zones[0].groups[1].blocks], ['立柱', '拱肋', '橫桿'])

    def test_box_culvert_and_cable_stayed_classification(self):
        scan = {
            'header': {'橋梁名稱': '特殊測試橋', '總橋孔數': '1', '檢測日期': '2025-06-01'},
            'rows': [
                _row('底板', {'位置': 'S001'}, '2 1 1 1', defects=[_defect('2 1 1 1', '裂縫', '修補', '1', '處', 'S1')]),
                _row('頂板', {'位置': 'S001'}, '1 _ _ _'),
                _row('端牆', {'位置': '橋頭'}, '1 _ _ _'),
                _row('斜撐', {'位置': 'S001'}, '2 1 2 2', defects=[_defect('2 1 2 2', '銹蝕', '塗裝', '1', '處', 'S1')]),
                _row('鋼纜(吊索)-斜張鋼纜', {'編號': 'C01'}, '2 2 2 2', defects=[_defect('2 2 2 2', '銹蝕', '塗裝', '1', '處', 'C01')]),
                _row('鋼纜錨碇裝置(橋塔端)', {'編號': 'C01'}, '1 _ _ _'),
            ],
        }
        plan = build_prior_plan(scan, mode='flat')
        groups = {g.key: [b.display_name for b in g.blocks] for g in plan.zones[0].groups}
        self.assertEqual(groups['upper_special'], ['斜撐', '鋼纜錨碇裝置(橋塔端)', '鋼纜(吊索)-斜張鋼纜'])
        self.assertEqual(groups['lower'], ['端牆', '頂板', '底板'])

    def test_export_docx_and_pdf_exclude_inspector_and_support_options(self):
        plan_single = build_prior_plan(_single_span_longmen(), mode='flat')
        plan_multi = build_prior_plan(_multi_span_meinan(), mode='span')

        with tempfile.TemporaryDirectory() as td:
            docx_path = export_prior_docx(plan_multi, Path(td) / '梅南橋-分跨.docx', include_check_col=True)
            self.assertTrue(docx_path.is_file())
            doc = Document(str(docx_path))
            all_text = '\n'.join(p.text for p in doc.paragraphs)
            for t in doc.tables:
                for r in t.rows:
                    all_text += '\n' + ' | '.join(c.text for c in r.cells)
            # 嚴格確認不輸出檢測人員與開始／結束照片
            self.assertNotIn('王測試', all_text)
            self.assertNotIn('檢測開始照片', all_text)
            self.assertNotIn('檢測結束照片', all_text)
            # 確認包含多跨區段與現場核對欄
            self.assertIn('一、上構部分', all_text)
            self.assertIn('二、下構部分', all_text)
            self.assertIn('橋頭側', all_text)
            self.assertIn('橋尾側', all_text)
            self.assertIn('整體構件', all_text)
            self.assertIn('第 2 跨', all_text)
            self.assertNotIn('無法檢測（E=0）', all_text)
            self.assertIn('橋墩基礎', all_text)
            self.assertIn('現場核對', all_text)
            # 確認純黑白無底色（零 w:shd 陰影元素）
            from docx.oxml.ns import qn
            self.assertEqual(list(doc.element.iter(qn('w:shd'))), [])

            # 合併多座輸出 Word；PDF 由 Word 檔轉出（測試以假轉檔器代替 Word／LibreOffice）
            merged_docx = export_prior_docx([plan_single, plan_multi], Path(td) / '合併.docx')
            self.assertTrue(merged_docx.is_file())
            from bridgefill.core import prior_sheet_docx
            seen = []

            def fake(docx, pdf, timeout):
                seen.append(Document(str(docx)).paragraphs[0].text if Document(str(docx)).paragraphs else '')
                pdf.write_bytes(b'%PDF-1.4 test')
                return True
            original = prior_sheet_docx.CONVERTERS[:]
            prior_sheet_docx.CONVERTERS[:] = [fake]
            try:
                pdf = export_prior_pdf([plan_single, plan_multi], Path(td) / '合併.pdf')
                self.assertTrue(pdf.read_bytes().startswith(b'%PDF'))
                self.assertEqual(len(seen), 1)
                prior_sheet_docx.CONVERTERS[:] = [lambda *a: False]
                with self.assertRaises(PdfConvertError):
                    export_prior_pdf(plan_single, Path(td) / '失敗.pdf')
            finally:
                prior_sheet_docx.CONVERTERS[:] = original
            self.assertFalse(list(Path(td).glob('*.xlsx')))

            # 僅輸出有缺失項目
            defects_only_plan = build_prior_plan(_single_span_longmen(), mode='flat', defects_only=True)
            self.assertEqual(defects_only_plan.total_rows, defects_only_plan.total_defects)
            self.assertGreater(defects_only_plan.total_defects, 0)

    def test_zone_classifier_edge_cases(self):
        self.assertEqual(classify_row_zone('河道', {'河川名稱': '濁水溪'})[0], 'overall')
        self.assertEqual(classify_row_zone('橋護欄', {'護欄材質': '鋼管'})[0], 'overall')
        self.assertEqual(classify_row_zone('伸縮縫', {'位置': '橋台(A)', '編號': '001'})[0], 'head')
        self.assertEqual(classify_row_zone('伸縮縫', {'位置': '橋台(A)', '編號': '002'})[0], 'tail')
        self.assertEqual(classify_row_zone('伸縮縫', {'位置': '橋墩(P)', '編號': '002'})[0], 'span_2')
        self.assertEqual(classify_row_zone('墩柱與帽梁', {'位置': 'P003', '編號': 'P03-1'})[0], 'span_3')
        self.assertEqual(classify_row_zone('主梁', {'位置': 'S001', '編號': '1G2'})[0], 'span_1')

    def test_mode_guardrails_and_clean_township_with_spans(self):
        # 不分跨支援單跨與多跨；分跨僅限多跨（單跨禁止分跨）
        ok_s_flat, _ = check_mode_compatibility(False, 'flat')
        ok_s_span, msg_s_span = check_mode_compatibility(False, 'span')
        ok_m_span, _ = check_mode_compatibility(True, 'span')
        ok_m_flat, _ = check_mode_compatibility(True, 'flat')
        self.assertTrue(ok_s_flat)
        self.assertFalse(ok_s_span)
        self.assertIn('不分跨', msg_s_span)
        self.assertTrue(ok_m_span)
        self.assertTrue(ok_m_flat)

        # 鄉鎮純文字去前綴歸類數字
        self.assertEqual(display_township('13.莿桐'), '莿桐')
        self.assertEqual(display_township('01、斗六'), '斗六')
        self.assertEqual(display_township('(05)虎尾'), '虎尾')
        self.assertEqual(display_township('13-西螺'), '西螺')
        self.assertEqual(display_township('集集'), '集集')

        # 總表目錄讀取鄉鎮純文字與跨數（Excel + Google client）
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / 'list.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '13.莿桐'
            ws.append(['序號', '二代系統ID', '橋梁名稱', '跨數', '系統填寫完成'])
            ws.append([1, '22454', '莿桐N6', 1, ''])
            ws.append([2, '22455', '梅南橋', 3, '2026-11-28'])
            wb.save(xlsx)
            cat = load_list_bridges(local_path=xlsx)
            self.assertEqual(cat['bridges'][0]['township'], '莿桐')
            self.assertEqual(cat['bridges'][0]['spans'], '1')
            self.assertEqual(cat['bridges'][1]['spans'], '3')

        class FakeGoogle:
            def list_bridges(self):
                return {
                    'sheets': ['13.莿桐'],
                    'bridges': [{'sheet': '13.莿桐', 'name': '莿桐N6', 'id': '22454', 'spans': '2', 'done': ''}],
                }

        gcat = load_list_bridges(google_client=FakeGoogle())
        self.assertEqual(gcat['bridges'][0]['township'], '莿桐')
        self.assertEqual(gcat['bridges'][0]['spans'], '2')

        # 舊版已部署 Code.gs（list_bridges 未回傳 spans）：自動改由 export_all 讀取 G 欄「跨數」
        class LegacyGoogle:
            def list_bridges(self):
                return {
                    'sheets': ['13.莿桐'],
                    'bridges': [
                        {'sheet': '13.莿桐', 'row': 2, 'name': '莿桐N6', 'id': '22454', 'done': ''},
                        {'sheet': '13.莿桐', 'row': 3, 'name': '福德橋-647', 'id': '22455', 'done': ''},
                    ],
                }

            def export_all(self):
                return {
                    'ok': True,
                    'sheets': [{
                        'name': '13.莿桐',
                        'headers': ['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '道路等級', '路線', '跨數'],
                        'rows': [
                            ['1', '22454', '13-001CT', '莿桐N6', '鄉道', '雲49', '3'],
                            ['2', '22455', '13-002CS', '福德橋-647', '鄉道', '雲49', '1'],
                        ],
                    }],
                }

        lcat = load_list_bridges(google_client=LegacyGoogle())
        self.assertEqual([b['spans'] for b in lcat['bridges']], ['3', '1'])

    def test_v50_storage_hierarchy_and_session_discovery(self):
        """驗證 v5.0 scan/temp 統一階層（縣市政府/表中鄉鎮市含數字）與 now-output 單一完成檔。"""
        import json
        from bridgefill.core.review import Review, clear_sessions, saved_sessions
        from bridgefill.core.storage import (
            basic_file_path, check_file_path, current_file_path, output_file_path,
            prior_file_path, write_completed_output,
        )
        with tempfile.TemporaryDirectory() as td:
            store_dir = Path(td) / 'scan'
            temp_dir = Path(td) / 'temp'
            scan_dir = temp_dir / 'scan'
            review_dir = temp_dir / 'review'

            p_prior = prior_file_path(store_dir, '雲林縣政府', '13.莿桐', '2024-10-12', '莿桐N6')
            p_basic = basic_file_path(store_dir, '雲林縣政府', '13.莿桐', '2026-11-28', '莿桐N6')
            p_cur = current_file_path(temp_dir, '雲林縣政府', '13.莿桐', '2026-11-28', '莿桐N6')
            p_chk = check_file_path(temp_dir, '雲林縣政府', '13.莿桐', '2026-11-28', '莿桐N6')
            p_out = output_file_path(temp_dir, '雲林縣政府', '13.莿桐', '2026-11-28', '莿桐N6')

            self.assertEqual(p_prior, store_dir / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata' / '2024-10-12-莿桐N6-前期.json')
            self.assertEqual(p_basic, store_dir / '雲林縣政府' / '13.莿桐' / 'pre-brigdeFEdata' / '2026-11-28-莿桐N6-基本資料.json')
            self.assertEqual(p_cur, temp_dir / '雲林縣政府' / '13.莿桐' / 'now-brigdedata' / '2026-11-28-莿桐N6-本期.json')
            self.assertEqual(p_chk, temp_dir / '雲林縣政府' / '13.莿桐' / 'now-check' / '2026-11-28-莿桐N6-核對.json')
            self.assertEqual(p_out, temp_dir / '雲林縣政府' / '13.莿桐' / 'now-output' / '2026-11-28-莿桐N6-完成.json')

            p_cur.parent.mkdir(parents=True, exist_ok=True)
            p_cur.write_text(json.dumps({'header': {'橋梁名稱': '莿桐N6', '檢測日期': '2026-11-28', '管理機關': '雲林縣政府'}, 'rows': []}, ensure_ascii=False), encoding='utf-8')
            Review('莿桐N6', '2026-11-28', '2024-10-12').save(p_chk)
            write_completed_output(p_out, {'bridge': '莿桐N6', 'custom_fields': {'values': {'橋名牌': '良好'}}})

            sessions = saved_sessions(scan_dir, review_dir)
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]['bridge'], '莿桐N6')
            self.assertEqual(sessions[0]['township'], '13.莿桐')
            self.assertTrue(sessions[0]['completed'])
            self.assertEqual(sessions[0]['output_path'], p_out)

            removed = clear_sessions(sessions, scan_dir, review_dir)
            self.assertEqual({p.name for p in removed}, {'2026-11-28-莿桐N6-本期.json', '2026-11-28-莿桐N6-核對.json', '2026-11-28-莿桐N6-完成.json'})
            self.assertEqual(saved_sessions(scan_dir, review_dir), [])

    def test_excel_access_lookup_and_output_below_basic_info(self):
        """匯入前期總表 Excel 自動匹配下橋路徑與輔助設備，並輸出於 Word／Excel 基本資料下方。"""
        from openpyxl import Workbook
        scan = _multi_span_meinan()
        scan['rows'][0]['keys'] = {'inventory_id': '30700'}

        with tempfile.TemporaryDirectory() as td:
            xlsx = Path(td) / '113年橋梁總表.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.title = '01.斗六'
            ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '下橋路徑(ABCD)', '輔助設備(A/B)'])
            ws.append([1, '30700', '10-069SA', '梅南橋', 'B\n需用橋檢車檢測\n注意橋下水深', 'B\n橋檢車'])
            wb.save(xlsx)

            lk = load_access_lookup_from_excel(xlsx)
            self.assertEqual(lk['with_access'], 1)
            ap, ax = lookup_access_for_scan(lk, scan)
            self.assertIn('需用橋檢車檢測', ap)
            self.assertIn('橋檢車', ax)

            plan = build_prior_plan(scan, mode='span', access_path=ap, access_aux=ax)
            docx_path = export_prior_docx(plan, Path(td) / '梅南橋-含下橋路徑.docx')
            doc = Document(str(docx_path))
            # 基本資料表（第 1 張表）最末列即為「下橋路徑 | 輔助設備」
            hdr_tbl = doc.tables[0]
            last_row_text = ' | '.join(c.text for c in hdr_tbl.rows[-1].cells)
            self.assertIn('下橋路徑', last_row_text)
            self.assertIn('需用橋檢車檢測', last_row_text)
            self.assertIn('輔助設備', last_row_text)
            self.assertIn('橋檢車', last_row_text)

            # Google 試算表查詢亦支援
            class FakeG:
                def list_bridges(self):
                    return {'bridges': [{'id': '30700', 'name': '梅南橋', 'access_path': 'D\nA1上游側徒步下橋', 'access_aux': ''}]}
            glk = load_access_lookup_from_google(FakeG())
            self.assertEqual(lookup_access_for_scan(glk, scan), ('D\nA1上游側徒步下橋', ''))


if __name__ == '__main__':
    unittest.main()


class HeadTailJointLeakTests(unittest.TestCase):
    """6.8.003：分跨輸出時，橋頭／橋尾（A1／A2）伸縮縫的漏水／滲水也歸下構（與各跨相同），其他劣化留上構。"""

    def test_a1_a2_joint_leak_goes_to_lower(self):
        scan = _multi_span_meinan()
        for row in scan['rows']:
            if row['component'] == '伸縮縫' and row['columns'].get('編號') == 'A001':
                row['defects'].append(_defect('2 4 1 2', '伸縮縫間雜物堆積', '空氣壓縮機伸縮縫清除', '14', '公尺', 'A1 積土(14m)'))
        plan = build_prior_plan(scan, mode='span')
        where = {}
        for z in plan.zones:
            for g in z.groups:
                for b in g.blocks:
                    if b.component == '伸縮縫':
                        for e in b.entries:
                            where.setdefault(e.remark, []).append(g.key)
        self.assertEqual(where['A1 滲水(14m)'], ['lower_head'])
        self.assertEqual(where['A2 漏水(15m)'], ['lower_tail'])
        self.assertEqual(where['A1 積土(14m)'], ['upper_head'])           # 非漏水留上構
        self.assertEqual(where['P1 漏水'], ['lower_span_1'])               # 各跨原本規則不變
