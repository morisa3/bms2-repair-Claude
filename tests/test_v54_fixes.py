"""v5.4.000.0 現場實測 11 項修補、效能優化與防寫錯橋回歸測試。"""
from pathlib import Path
from types import SimpleNamespace
import threading

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from bridgefill.core import bridge_list, matching
from bridgefill.core.editing import split_remark
from bridgefill.core.prior_sheet import (
    _select_id_columns,
    build_prior_plan,
    load_access_lookup_from_excel,
    lookup_meta_for_scan,
)
from bridgefill.core.prior_sheet_docx import export_prior_docx, export_prior_xlsx
from bridgefill.core.scheduler import load_list_bridges
from bridgefill.ui.filler import FillError, SiteFiller


# ---------------------------------------------------------------- 1. 備註換行防崩潰（北祥橋）

def test_split_remark_handles_newlines_and_none():
    raw = 'S1-G1-0~8  蜂窩混泥土剝落鋼筋外露\n (8M*1M)'
    prefix, body, tail = split_remark(raw)
    assert prefix == 'S1-G1-0~8'
    assert '蜂窩混泥土剝落鋼筋外露' in body
    assert '(8M*1M)' in tail

    # CRLF 與 None 皆不可拋錯
    p2, b2, t2 = split_remark('A1-1 裂縫\r\n(L=2m)\r\n。')
    assert p2 == 'A1-1'
    assert '裂縫' in b2
    assert '(L=2m)' in t2
    assert split_remark(None) == ('', '', '')


def test_bridge_list_build_with_multiline_remark():
    scan = {
        'header': {'橋梁名稱': '北祥橋', '檢測日期': '2024-09-23'},
        'rows': [{
            'component': '主梁',
            'keys': {'component_form': 'girder', 'component_id': '1'},
            'columns': {'位置': '主', '編號': '1G1'},
            'deru': '3222',
            'status': '缺失',
            'defects': [{
                'deru': '3222',
                'status': '缺失',
                'repaired': False,
                'fields': {
                    'd': '3', 'e': '2', 'r': '2', 'u': '2',
                    'deterioration': '混凝土剝落鋼筋外露',
                    'method': '鋼筋除鏽及混凝土修補',
                    'amount': '8',
                    'unit': 'm2',
                    'remark': 'S1-G1-0~8  蜂窩混泥土剝落鋼筋外露\n (8M*1M)',
                },
            }],
        }],
    }
    defects = matching.defects_from_scan(scan, '前期')
    items = bridge_list.prior_items(defects, 2024)
    _system, values, _notes = bridge_list.build(
        bridge_list.Sources(inventory_id='1001', header=scan['header'], prior_items=items)
    )
    assert '蜂窩混泥土剝落鋼筋外露' in values.get('prior2', '')


# ---------------------------------------------------------------- 2. 表頭三層補齊與總表後援

def test_prior_sheet_header_three_tier_fallback(tmp_path):
    # 建立模擬總表 Excel（含隱藏欄位的語意：總長、最大淨寬、道路等級、二代系統ID）
    wb = Workbook()
    ws = wb.active
    ws.title = '13.西螺鎮'
    ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '道路等級', '路線', '跨數', '橋長', '最大淨寬', '下橋路徑(ABCD)', '輔助設備(A/B)'])
    ws.append([1, '887766', '14-037CS', '西螺測試橋', '鄉道', '雲43線', '2', '42.5', '9.8', 'A 路旁直達', 'A 無'])
    # 模擬使用者隱藏欄位
    ws.column_dimensions['E'].hidden = True
    ws.column_dimensions['H'].hidden = True
    xlsx_path = tmp_path / 'list.xlsx'
    wb.save(xlsx_path)

    lookup = load_access_lookup_from_excel(xlsx_path)
    scan = {
        'header': {'橋梁名稱': '西螺測試橋', '檢測日期': '2025-06-02'},
        'rows': [],
    }
    meta = lookup_meta_for_scan(lookup, scan)
    assert meta['inventory_id'] == '887766'
    assert meta['total_length'] == '42.5'
    assert meta['width_max'] == '9.8'
    assert meta['road_lv'] == '鄉道'
    assert meta['township'] == '西螺鎮'

    plan = build_prior_plan(scan, basic={}, list_meta=meta, mode='flat')
    assert plan.header['二代系統ID'] == '887766'
    assert plan.header['橋梁總長'] == '42.5M'
    assert plan.header['橋梁淨寬'] == '9.8M'
    assert plan.header['道路等級'] == '鄉道'
    assert plan.header['所在鄉區'] == '西螺鎮'


# ---------------------------------------------------------------- 3. 擴建橋智慧編號欄（西螺N7）

def test_expanded_bridge_select_id_columns_vs_normal():
    # v5.6 依現場回饋還原前期文件識別欄為原始前兩欄順序（避免擴建／無擴建誤換空白編號欄）
    expanded_abutment = [
        {'columns': {'位置': '主', '橋台位置': '近端', '編號': 'A001'}},
        {'columns': {'位置': '主', '橋台位置': '遠端', '編號': 'A002'}},
        {'columns': {'位置': '右側', '橋台位置': '近端', '編號': 'A1'}},
        {'columns': {'位置': '左側', '橋台位置': '近端', '編號': 'A1'}},
    ]
    assert _select_id_columns('橋台', expanded_abutment) == ['位置', '橋台位置']

    expanded_endwall = [
        {'columns': {'位置': '右側', '橋台位置': '近端', '編號': '1-1', '橋台編號': 'A1-1'}},
        {'columns': {'位置': '右側', '橋台位置': '近端', '編號': '1-2', '橋台編號': 'A1-2'}},
    ]
    assert _select_id_columns('端牆', expanded_endwall) == ['位置', '橋台位置']

    normal_abutment = [
        {'columns': {'位置': '主', '橋台位置': '近端', '編號': 'A001'}},
        {'columns': {'位置': '主', '橋台位置': '遠端', '編號': 'A002'}},
    ]
    assert _select_id_columns('橋台', normal_abutment) == ['位置', '橋台位置']


# ---------------------------------------------------------------- 4. Word/Excel 二代系統ID + 維修欄（未修／□）

def test_prior_sheet_docx_and_xlsx_id_and_repair_column(tmp_path):
    scan = {
        'header': {'橋梁名稱': '測試橋', '橋梁編號': 'B-01', '檢測日期': '2025-05-01'},
        'rows': [
            {
                'component': '橋台',
                'columns': {'位置': '主', '橋台位置': '近端'},
                'deru': '2,2,1,2',
                'status': '缺失',
                'defects': [
                    {'deru': '2,2,1,2', 'status': '缺失', 'repaired': False, 'fields': {'deterioration': '裂縫', 'remark': 'A1裂縫'}},
                    {'deru': '2,1,1,1', 'status': '缺失', 'repaired': True, 'fields': {'deterioration': '剝落', 'remark': 'A1剝落已修'}},
                ],
            },
            {
                'component': '橋護欄',
                'columns': {'位置': '主', '護欄材質': '混凝土'},
                'deru': '1,0,0,0',
                'status': '良好',
                'defects': [],
            },
        ],
    }
    plan = build_prior_plan(scan, mode='flat', inventory_id='654321')
    docx_p = tmp_path / 'out.docx'
    xlsx_p = tmp_path / 'out.xlsx'
    export_prior_docx([plan], docx_p)
    export_prior_xlsx([plan], xlsx_p)

    doc = Document(str(docx_p))
    row0_texts = [c.text.strip() for c in doc.tables[0].rows[0].cells]
    assert '二代系統ID' in row0_texts
    assert '654321' in row0_texts

    abutment_tbl = next(t for t in doc.tables[1:] if '橋台' in t.rows[0].cells[-1].text)
    col_headers = [c.text.strip() for c in abutment_tbl.rows[1].cells]
    assert col_headers[-1] == '維修'
    assert abutment_tbl.rows[2].cells[-1].text.strip() == '未修／□'
    assert abutment_tbl.rows[3].cells[-1].text.strip() == '已維修'

    railing_tbl = next(t for t in doc.tables[1:] if '橋護欄' in t.rows[0].cells[-1].text)
    assert railing_tbl.rows[2].cells[-1].text.strip() == ''

    wb = load_workbook(xlsx_p)
    ws = wb.active
    all_vals = [str(cell.value or '') for row in ws.iter_rows() for cell in row]
    assert '二代系統ID' in all_vals
    assert '654321' in all_vals
    assert '未修／□' in all_vals
    assert '已維修' in all_vals


# ---------------------------------------------------------------- 5. 總表選橋含「序號」欄

def test_load_list_bridges_includes_serial(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = '01.斗六市'
    ws.append(['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '跨數'])
    ws.append([12, '5001', 'DL-01', '斗六測試橋', 3])
    p = tmp_path / 'list.xlsx'
    wb.save(p)

    catalog = load_list_bridges(p)
    bridges = catalog['bridges']
    assert len(bridges) == 1
    assert bridges[0]['serial'] == '12'
    assert bridges[0]['name'] == '斗六測試橋'
    assert bridges[0]['spans'] == '3'


# ---------------------------------------------------------------- 6. 四層防寫錯橋（A橋意見不得寫入B橋）

def test_filler_write_opinion_aborts_on_bridge_name_mismatch():
    fake_html = '<html><body><table><tr><th>橋梁名稱</th><td>乙橋</td></tr></table></body></html>'

    class FakeLog:
        def __init__(self):
            self.marks = []
        def mark(self, key, status, target, message):
            self.marks.append((key, status, message))
        def get(self, _key):
            return {}

    fake_filler = SiteFiller.__new__(SiteFiller)
    fake_filler.patient = lambda fn, url: fake_html
    fake_filler.get = lambda url: fake_html
    log = FakeLog()

    with pytest.raises(FillError, match='不符，已中止送出以防誤寫他橋'):
        fake_filler.write_opinion(
            'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,999/',
            '甲橋檢測員意見',
            '',
            log,
            expected_bridge='甲橋',
        )
    assert log.marks and '乙橋' in log.marks[-1][2] and '甲橋' in log.marks[-1][2]


def test_opinion_mixin_blocks_stale_owner_and_resets():
    from bridgefill.ui.opinion_mixin import OpinionMixin

    class DummyWidget:
        def __init__(self):
            self.text = ''
            self.enabled = True
        def setPlainText(self, t):
            self.text = t
        def toPlainText(self):
            return self.text
        def setEnabled(self, e):
            self.enabled = e
        def clear(self):
            self.text = ''
        def setText(self, t):
            self.text = t
        def setStyleSheet(self, _s):
            pass
        def setCurrentIndex(self, _i):
            pass

    class DummyOwner(OpinionMixin):
        def __init__(self):
            self.header = {'橋梁名稱': '乙橋', '檢測日期': '2026-11-30'}
            self.current_main = 'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,222/'
            self.opinion_items = []
            self.opinion_edit = DummyWidget()
            self.opinion_edit.setPlainText('甲橋的殘留意見')
            self.opinion_list = DummyWidget()
            self.opinion_status = DummyWidget()
            self.opinion_target_label = DummyWidget()
            self.buttons = {'opinion_write': DummyWidget()}
            self._opinion_owner = ('甲橋', '2026-11-30', 'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_content/inspect_id,111/')
            self.busy = False
            self.logs = []
        def log(self, msg):
            self.logs.append(msg)

    owner = DummyOwner()
    # 歸屬是甲橋但目前開啟乙橋 → 呼叫 reset_opinion_panel 會立刻清空並鎖定
    owner.reset_opinion_panel()
    assert owner.opinion_edit.toPlainText() == ''
    assert owner.buttons['opinion_write'].enabled is False
    assert owner._opinion_owner is None


# ---------------------------------------------------------------- 7. 背景執行緒 run_bg 與免重複 reload

def test_run_bg_executes_off_main_thread_and_propagates_errors():
    from PySide6.QtWidgets import QApplication
    from bridgefill.ui.ui_constants import run_bg

    _app = QApplication.instance() or QApplication([])
    main_tid = threading.get_ident()
    worker_tids = []

    def work(x, y=1):
        worker_tids.append(threading.get_ident())
        return x + y

    assert run_bg(work, 40, y=2) == 42
    assert worker_tids and worker_tids[0] != main_tid

    def boom():
        raise RuntimeError('模擬網路失敗')

    with pytest.raises(RuntimeError, match='模擬網路失敗'):
        run_bg(boom)


def test_open_photos_skips_reload_when_same_url():
    from PySide6.QtCore import QUrl
    from bridgefill.ui.ui_constants import open_photos

    calls = []

    class DummyView:
        def __init__(self, current_url):
            self._url = QUrl(current_url)
        def url(self):
            return self._url
        def probe(self, script, cb):
            calls.append(('probe', len(script)))
            cb(None)
        def open(self, url):
            calls.append(('open', url))
        def leave_to(self, url):
            calls.append(('leave_to', url))

    target = 'https://bms2.iot.gov.tw/inspect/inspect/damage/1234'
    v = DummyView(target)
    open_photos(v, target, photos_only=False)
    # 相同網址不應重新 open()/leave_to()，直接透過 probe 捲動至照片區
    assert not any(c[0] in ('open', 'leave_to') for c in calls)
    assert any(c[0] == 'probe' for c in calls)


# ---------------------------------------------------------------- 8. 單跨無 H= 淨高（橋下淨高:2.55m）

def test_single_span_height_without_h_prefix():
    from bridgefill.core.list_fields import compute_railing_to_bed, format_height, heights_value
    from bridgefill.core.opinion import heights as opinion_heights
    from bridgefill.site.pages import parse_clearance

    opinion = '1. 主梁混凝土剝落，建議持續追蹤。\n橋下淨高:2.55m'
    assert heights_value(opinion) == '2.55'
    assert heights_value('梁下淨高：約 3.2 公尺') == '3.20'
    assert heights_value('橋下淨高(m)：2.8') == '2.80'
    # 編號條目不應被誤判為淨高
    assert heights_value('橋下淨高：\n3. 護欄損壞') == ''
    assert format_height('橋下淨高:2.55m') == '2.55'
    assert compute_railing_to_bed('橋下淨高:2.55m', '1.1', '0.2', '0.5') == 4.35
    from decimal import Decimal
    assert parse_clearance(opinion) == {'H': Decimal('2.55')}
    assert opinion_heights({'總橋孔數': '1'}, {'檢測員意見': opinion}, has_girder=False) == '橋下淨高：H=2.55m'


# ---------------------------------------------------------------- 9. v5.4.001 公司實測 8 項回歸測試

def test_discover_prior_entries_keeps_latest_year_only(tmp_path):
    """Q1：同一座橋有 2018／2020（維修追溯）與 2024 前期檔時，預設只保留最新 2024 年。"""
    import json
    from bridgefill.ui.prior_sheet_mixin import PriorSheetMixin

    pre_dir = tmp_path / 'scan' / '雲林縣政府' / '13.莿桐' / 'pre-brigdedata'
    pre_dir.mkdir(parents=True)
    for dt, is_trigger in (('2018-11-06', False), ('2020-05-15', True), ('2024-04-16', False)):
        payload = {
            'header': {'橋梁名稱': '莿桐N1', '檢測日期': dt},
            'rows': [{'component': '橋台', 'keys': {'inventory_id': '30001'}, 'columns': {'位置': '主'}, 'defects': []}],
        }
        if is_trigger:
            payload['repair_trigger'] = True
        (pre_dir / f'{dt}-莿桐N1-前期.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    class DummyHost(PriorSheetMixin):
        def __init__(self):
            self.store_dir = tmp_path / 'scan'
            self.scan_dir = tmp_path / 'temp_scan'
            self.temp_dir = tmp_path / 'temp'
            self.review_dir = tmp_path / 'review'
        def log(self, _m):
            pass

    entries = DummyHost()._discover_prior_entries(latest_only=True)
    assert len(entries) == 1
    assert entries[0]['bridge'] == '莿桐N1'
    assert entries[0]['date'] == '2024-04-16'


def test_top_slab_and_arch_hanger_rules_and_html():
    """Q3 & Q4：頂板劣化類型為「鋼筋、鋼腱或錨碇部位外露、銹蝕」，且拱橋吊材三構件可正確解析與配對規則。"""
    from bridgefill.core.editing import load_rules
    from bridgefill.site.pages import parse_inspection

    rules = load_rules(Path('templates/rules/劣化說明與維修單價v3.xlsx'))
    top_rebar = [r for r in rules if '頂板' in r['components'] and '鋼筋' in str(r.get('pattern', ''))]
    assert any(r['deterioration'] == '鋼筋、鋼腱或錨碇部位外露、銹蝕' for r in top_rebar)
    assert not any('鋼鍵' in r['deterioration'] for r in top_rebar)

    cover_rules = [r for r in rules if '鋼纜保護套管-吊材' in r['components']]
    anchor_rules = [r for r in rules if '鋼纜錨定裝置(吊材)' in r['components']]
    assert len(cover_rules) >= 4
    assert len(anchor_rules) >= 3

    sample_html = """
    <html><body>
      <table><tr><th>橋梁名稱</th><td>興同橋</td><th>檢測日期</th><td>2025-06-18</td></tr></table>
      <span class="header">鋼纜(吊索)-吊材</span>
      <table id="arch_susp">
        <tr><th>狀態</th><th>吊材編號</th><th>DERU</th><th>動作</th></tr>
        <tr><td></td><td>R1-1H01</td><td>_ 0 _ _</td>
            <td><a href="/bms3/inspect/inspect/der_list/component_form,arch_susp/component_id,1/inspect_id,9/inventory_id,30706/">詳細資料(1)</a></td></tr>
      </table>
      <span class="header">鋼纜保護套管-吊材</span>
      <table id="arch_susp">
        <tr><th>狀態</th><th>所屬吊材編號</th><th>DERU</th><th>動作</th></tr>
        <tr><td></td><td>R1-1H01</td><td>3 1 2 2</td>
            <td><a href="/bms3/inspect/inspect/der_list/component_form,arch_susp_cover/component_id,2/inspect_id,9/inventory_id,30706/">詳細資料(2)</a></td></tr>
      </table>
      <span class="header">鋼纜錨定裝置(吊材)</span>
      <table id="arch_susp">
        <tr><th>狀態</th><th>所屬吊材編號</th><th>DERU</th><th>動作</th></tr>
        <tr><td></td><td>R1-1H01</td><td>_ 0 _ _</td>
            <td><a href="/bms3/inspect/inspect/der_list/component_form,arch_susp_anchor/component_id,3/inspect_id,9/inventory_id,30706/">詳細資料(1)</a></td></tr>
      </table>
    </body></html>
    """
    pg = parse_inspection(sample_html)
    comps = [r.component for r in pg.rows]
    assert comps == ['鋼纜(吊索)-吊材', '鋼纜保護套管-吊材', '鋼纜錨定裝置(吊材)']


def test_watch_queue_timeout_retries_before_failing():
    """Q5：監看佇列連線逾時不直接判死，達重試上限才標失敗，且支援一鍵重排失敗項目。"""
    from bridgefill.core.scheduler import STATUS_FAILED, STATUS_WAITING, WatchQueue

    q = WatchQueue(max_retries=2)
    items = q.add_items([{'name': '測試橋', 'inventory_id': '123'}])
    it = items[0]
    assert q.mark_timeout(it, '開啟逾時') is True
    assert it.status == STATUS_WAITING and it.retry_count == 1
    assert q.mark_timeout(it, '開啟逾時') is True
    assert it.status == STATUS_WAITING and it.retry_count == 2
    assert q.mark_timeout(it, '開啟逾時') is False
    assert it.status == STATUS_FAILED
    assert q.retry_failed() == 1
    assert it.status == STATUS_WAITING and it.retry_count == 0


def test_expanded_bridge_labels_height_placeholder_and_u3_advice():
    """Q6, Q7, Q8：擴建側別前綴、前期淨高佔位（H=_m / P1=_m…）、U=3 應維修構件與系統維修工法。"""
    from bridgefill.core.opinion import Entry, entries_from
    from bridgefill.core.list_fields import build, defect_lines, height_placeholder
    from bridgefill.core.review import Review

    # Q6: 主結構 vs 擴建右側 同 S1 橋面板不混淆
    e_main = Entry('1', '橋面板', {'remark': 'S1 混凝土剝落', 'd_location': 'S1', 'method': '混凝土修復'}, 3, 2, 2, {}, {'位置': '主'})
    e_right = Entry('2', '橋面板', {'remark': 'S1 混凝土剝落', 'd_location': 'S1', 'method': '無收縮混凝土修補'}, 3, 2, 3, {}, {'位置': '右側'})
    lines = defect_lines([(e_main, 113), (e_right, 115)])
    assert 'S1橋面板混凝土剝落' in lines[2]
    assert '右側' not in lines[2]
    assert '右側S1橋面板混凝土剝落' in lines[3]

    # Q7: 淨高佔位
    assert height_placeholder(1) == 'H=_m'
    assert height_placeholder(2) == 'P1=_m'
    assert height_placeholder(4) == 'P1=_m\nP2=_m\nP3=_m'

    # Q7 + Q8: build() 填入前期淨高佔位與 U=3 應維修構件／維修工法
    _sys, vals, _notes = build(bridge_list.Sources(
        inventory_id='888',
        header={'橋梁名稱': '西螺N7', '總橋孔數': '3'},
        basic={'spans': '3'},
        prior_items=[(e_main, 113)],
        new_items=[(e_right, 115)],
        current_entries=[e_main, e_right],
        prior_height='',
    ))
    assert vals['height_prior'] == 'P1=_m\nP2=_m'
    assert vals['members'] == '右側橋面板'
    assert vals['advice'] == '無收縮混凝土修補'

    # Q8: entries_from() 保留 method 欄位
    d_cur = SimpleNamespace(
        period='本期', component='主梁', fields={'d': '3', 'e': '2', 'r': '2', 'u': '3', 'method': '鋼筋銹蝕處理', 'remark': '1G1 剝落'},
        context={'位置': '主'},
    )
    pair = SimpleNamespace(key='k1', current=d_cur, prior=None)
    rev = Review('測試橋', '2026-12-01', '2024-05-01')
    built = entries_from([pair], rev)
    assert built[0].fields['method'] == '鋼筋銹蝕處理'
