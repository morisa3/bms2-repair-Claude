"""維修設計助手核心邏輯（不需 Qt）。"""
import json
from pathlib import Path

from openpyxl import load_workbook

from bridgerepair.core import compare, folders, lnk, photos, repair_list, shortcuts, summary, workspace
from repair.samples import HEADS, basic, lnk_bytes, make_list, row, scans

def test_read_list_and_columns(tmp_path):
    path = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(path)
    rows = repair_list.read_list(path)
    assert [(r.sheet, r.item, r.name) for r in rows] == [
        ('北港待維修橋梁總表', 1, '過港橋'), ('北港待維修橋梁總表', 2, '四湖N40'), ('斗六待維修橋梁總表', 1, '鹿窟三號橋')]
    assert rows[1].label == '02.四湖N40' and rows[1].book == '115年待維修橋梁總表'
    cols = repair_list.column_map(HEADS)
    assert cols['lat'] == 5 and cols['lon'] == 6            # 重複的「橋頭GPS緯度」第二欄視為經度
    assert cols['prior3'] == 25 and cols['new2'] == 26


def test_summary_and_write_back(tmp_path):
    prior, latest = scans()
    values = summary.list_values('31132', basic(), latest, prior, [
        {'inspect_date': '2020-01-01', 'u': '3', 'component': '主梁', 'position': 's001', 'number': 'S1G1',
         'deterioration': '剝落', 'method': '混凝土修補', 'amount': '1', 'unit': 'm2', 'start': '', 'finish': '2021-03-01'}])
    assert values['id'] == '31132' and values['lat'] == '23.655379' and values['lon'] == '120.258935'
    assert values['full_width'] == '7.3' and values['girder_count'] == '2' and values['deck'] == '0.25'
    assert values['railing'] == '0.95'
    assert values['latest_date'] == '2025-06-09' and values['prior_date'] == '2023-05-01'
    # 同填報助手：前期觀測劣化以前期為主（前期敘述、前期 U=2、前期年份 112）
    assert 'S1主梁' in values['prior2'] or '主梁' in values['prior2']
    assert '(112年)' in values['prior2'] and values['prior3'] == '無'
    assert '護欄' in values['new2'] and values['new3'] == '無'
    assert '110' in values['repairs']
    assert values['repaired'].startswith('1.110年維修')                  # 更早的維修，原構件之後又出現劣化
    assert values['height_now'] == '2.45' and values['height_prior'] == '2.50'
    path = tmp_path / 'list.xlsx'
    make_list(path)
    bridge = repair_list.read_list(path)[1]
    report = repair_list.write_rows(path, [(bridge, values)], backup_dir=tmp_path / 'bk')
    assert '寫入' in report[0] and list((tmp_path / 'bk').iterdir())
    ws = load_workbook(path)['北港待維修橋梁總表']
    assert ws.cell(3, 2).value == 31132 and ws.cell(3, 4).value == '四湖N40'
    assert ws.cell(3, 10).value == 12 and ws.cell(3, 14).value == 7.3
    assert ws.cell(3, 21).value == '人工值'                    # 人工欄位不覆蓋
    assert ws.cell(3, 30).value == '2025-06-09'
    assert ws.cell(3, 1).fill.fgColor.rgb.endswith('92D050')     # 序號綠色＝已建檔
    assert repair_list.read_list(path)[1].done


def test_write_rules_same_as_fill_system(tmp_path):
    """寫入規則同填報助手：系統資料不同標橘底不覆寫；前期欄人工修改後不覆寫；漏檢提醒紅色粗體；新橋、無新增。"""
    prior, latest = scans()
    prior['rows'].append(dict(row('護欄', 'R2', [], 'A2'), uninspected=True))
    values = summary.list_values('31132', basic(), latest, prior, [])
    assert '未有檢測紀錄(112年)' in values['prior2'] and values['_red']['prior2']
    assert values['repaired'] == '無'
    path = tmp_path / 'list.xlsx'
    make_list(path)
    wb = load_workbook(path)
    wb['北港待維修橋梁總表'].cell(3, 10).value = 13          # 總表橋長與系統不同
    wb.save(path)
    bridge = repair_list.read_list(path)[1]
    report = repair_list.write_rows(path, [(bridge, values)])
    assert '與系統不同 1 欄' in report[0]
    ws = load_workbook(path, rich_text=True)['北港待維修橋梁總表']
    cell = ws.cell(3, 10)
    assert cell.value == 13 and cell.fill.fgColor.rgb.endswith('F8CBAD') and '系統值：12' in cell.comment.text
    prior2 = ws.cell(3, 24)
    assert '維修助手產生' in prior2.comment.text and 'TextBlock' in repr(prior2.value)
    prior2.value = '人工改過'
    ws.parent.save(path)
    repair_list.write_rows(path, [(bridge, values)])
    assert load_workbook(path)['北港待維修橋梁總表'].cell(3, 24).value == '人工改過'
    fresh = summary.list_values('1', basic(), latest, None, None)
    assert fresh['prior2'] == fresh['prior3'] == summary.NEW_BRIDGE_TEXT
    _, clean = scans()
    clean['rows'] = clean['rows'][:1]
    assert summary.list_values('1', basic(), clean, prior, None)['new2'] == '本期無新增劣化'
    repair_list.mark_rows(path, [bridge], False)
    assert not repair_list.read_list(path)[1].done


def test_write_refuses_shifted_rows(tmp_path):
    path = tmp_path / 'list.xlsx'
    make_list(path)
    bridge = repair_list.read_list(path)[0]
    wb = load_workbook(path)
    wb['北港待維修橋梁總表'].cell(2, 4).value = '別的橋'
    wb.save(path)
    report = repair_list.write_rows(path, [(bridge, {'id': '1'})])
    assert '未寫入' in report[0]


def test_folders(tmp_path):
    f = folders.bridge_folder(tmp_path, '雲林縣政府', '115年待維修橋梁總表', '北港待維修橋梁總表', 14, '椬梧橋')
    assert f == tmp_path / '雲林縣政府' / '115年待維修橋梁總表' / '北港待維修橋梁總表' / '14.椬梧橋'
    joined = folders.bridge_folder(tmp_path, '雲林縣政府', 'A', 'B', 3, 'X', layout='joined')
    assert joined == tmp_path / '雲林縣政府' / 'AB' / '03.X'
    folders.ensure(f)
    assert [p.name for p in sorted(f.iterdir())] == list(folders.SUBFOLDERS)
    assert folders.find_bridge_folder(tmp_path, '115年待維修橋梁總表', '北港待維修橋梁總表', 14, '椬梧橋') == f
    assert folders.county_of('', '雲林縣斗六市公所') == '雲林縣政府'


def test_lnk_parse(tmp_path):
    link = tmp_path / 'a.lnk'
    link.write_bytes(lnk_bytes('V:\\雲林縣政府\\照片', '', net_name='\\\\192.168.1.235\\V'))
    found = lnk.parse_lnk(link)
    assert found.local_path == 'V:\\雲林縣政府\\照片'
    assert found.is_directory
    bad = tmp_path / 'b.lnk'
    bad.write_bytes(b'not a link')
    try:
        lnk.parse_lnk(bad)
    except lnk.LnkError:
        pass
    else:
        raise AssertionError('should fail')


def test_shortcuts_match(tmp_path):
    group = tmp_path / '北港'
    group.mkdir()
    target = tmp_path / 'photos' / '椬梧橋'
    target.mkdir(parents=True)
    (target / 'IMG_2.jpg').write_bytes(b'x')
    (target / 'IMG_10.jpg').write_bytes(b'x')
    (group / '14. 18-065 椬梧橋 1150130 0219.lnk').write_bytes(lnk_bytes(str(target)))
    (group / '09. 19-058 東湖橋(原湖東橋) 1150123 0219.lnk').write_bytes(lnk_bytes('V:\\x'))
    (tmp_path / '斗六').mkdir()
    (tmp_path / '斗六' / '14. 12-076CT 水田仔一號橋 1150202.lnk').write_bytes(lnk_bytes('V:\\y'))
    assert shortcuts.parse_name('14. 18-065 椬梧橋 1150130 0219') == (14, '18-065', '椬梧橋', '1150130')
    assert shortcuts.parse_name('19. 04-041CS 土庫N55 1150209') == (19, '04-041CS', '土庫N55', '1150209')
    links = shortcuts.scan_links(tmp_path)
    assert len(links) == 3
    found = shortcuts.find_link(links, '北港待維修橋梁總表', 14, '椬梧橋')
    assert found.code == '18-065' and Path(found.target) == target
    assert shortcuts.find_link(links, '斗六待維修橋梁總表', 14, '水田仔一號橋').group == '斗六'
    assert shortcuts.find_link(links, '斗六待維修橋梁總表', 14, '不存在橋') is None
    assert shortcuts.find_link(links, '北港待維修橋梁總表', 9, '東湖橋(原湖東橋)').item == 9
    assert [p.name for p in photos.list_images(target)] == ['IMG_2.jpg', 'IMG_10.jpg']


def test_photo_plan_index_and_compare(tmp_path):
    prior, latest = scans()
    items = photos.plan(latest, '最新期') + photos.plan(prior, '前一期')
    assert [Path(i.file).name for i in items][:2] == ['001_主梁_G1_混凝土剝落鋼筋外露_1.jpg',
                                                       '001_主梁_G1_混凝土剝落鋼筋外露_示意圖1.jpg'] or \
        all(i.file.startswith('最新期_2025-06-09/') for i in items[:3])
    assert {i.kind for i in items} == {'real', 'mark'}
    root = tmp_path / '03.brigdePic'
    for i in items[:2]:
        (root / i.file).parent.mkdir(parents=True, exist_ok=True)
        (root / i.file).write_bytes(b'img')
    photos.write_index(root, items)
    index = photos.read_index(root)
    assert len(index['by_der']['21']) == 2 and '22' not in index['by_der']
    model = compare.build_side_compare(prior, latest, index['by_der'], bridge_title='四湖N40')
    assert model.stats['prior_defects'] >= 1 and model.stats['current_defects'] >= 2
    assert model.stats['local_photos'] == 2 and model.stats['missing_photos'] >= 1
    page = compare.render_side_compare_html(model)
    assert 'photo://' in page and '[照片(2)]' in page and '未下載' in page and '護欄' in page
    assert '前一期檢測紀錄' in page and '最新期檢測紀錄' in page
    # 21 欄並排表頭
    assert '劣化類型' in page and '維修工法' in page and '備註' in page
    u3_page = compare.render_side_compare_html(model, min_u=3)
    assert '護欄' not in u3_page.split('最新期檢測紀錄')[1]


def test_create_workbook_and_manual_edits(tmp_path):
    path = tmp_path / '新建待維修總表.xlsx'
    repair_list.create_workbook(path, [
        ('斗六待維修橋梁總表', ['鹿窟三號橋', '馬西橋']),
        ('北港待維修橋梁總表', ['過港橋']),
    ])
    bridges, sheets = repair_list.read_workbook(path)
    assert sheets == ['斗六待維修橋梁總表', '北港待維修橋梁總表']
    assert [(b.sheet, b.item, b.name) for b in bridges] == [
        ('斗六待維修橋梁總表', 1, '鹿窟三號橋'),
        ('斗六待維修橋梁總表', 2, '馬西橋'),
        ('北港待維修橋梁總表', 1, '過港橋'),
    ]
    assert len(bridges[0].headers) == len(repair_list.TEMPLATE_HEADERS)

    # 編輯人工欄位與鎖定欄位並回存
    changed = repair_list.save_manual_edits(
        path, bridges[0],
        {'girder_height': '1.25', 'girder_width': '0.5', 'prior2': '人工整理前期劣化'},
        backup_dir=tmp_path / 'bk',
    )
    assert changed == 3
    reloaded = repair_list.read_list(path)[0]
    assert reloaded.values['girder_height'] == '1.25'
    assert reloaded.values['girder_width'] == '0.5'
    assert reloaded.values['prior2'] == '人工整理前期劣化'

    # 後續程式自動 write_rows 不應覆蓋已人工編輯的鎖定欄 prior2
    repair_list.write_rows(path, [(reloaded, {'prior2': '程式重算值', 'length': '20'})])
    after = repair_list.read_list(path)[0]
    assert after.values['prior2'] == '人工整理前期劣化'
    assert after.values['length'] == '20'

    # 新增一座橋到工作表
    new_row = repair_list.append_bridge_row(path, '北港待維修橋梁總表', '福安橋')
    assert new_row == 3
    all_b = repair_list.read_list(path)
    assert any(b.sheet == '北港待維修橋梁總表' and b.name == '福安橋' and b.item == 2 for b in all_b)


def test_workspace_roundtrip(tmp_path):
    prior, latest = scans()
    folder = folders.ensure(tmp_path / 'b')
    workspace.save_meta(folder, inventory_id='31132', county='雲林縣政府')
    workspace.save_basic(folder, '31132', latest['header'], basic())
    workspace.save_scan(folder, '最新期', latest)
    workspace.save_scan(folder, '前一期', prior)
    workspace.save_repairs(folder, [])
    data = workspace.load(folder)
    assert data.inventory_id == '31132' and data.latest_date() == '2025-06-09' and data.prior_date() == '2023-05-01'
    assert data.repairs == []
    cad_path = workspace.save_cad(data, '北港/14.椬梧橋', excel_values={'girder_height': '1.1', 'section': 'H=1.1m'})
    cad = json.loads(cad_path.read_text(encoding='utf-8'))
    assert cad['superstructure'] == '板橋'                 # RC版梁
    assert cad['dimensions']['full_width'] == '7.3' and cad['spans'][0]['girders'] == ['S1G1', 'S1G2']
    assert cad['dimensions']['girder_height'] == '1.1' and cad['cad_geometry']['lower']['section_estimate'] == 'H=1.1m'
    assert cad['cad_geometry']['upper']['railing_height'] == '0.95'
    assert cad['cad_geometry']['lower']['bridge_type'] == '板橋'
    assert [t['no'] for t in cad['repair_targets']] == ['No.1', 'No.2'] and cad['repair_targets'][0]['u'] == 3
    assert cad['repair_targets'][0]['caption'] == '混凝土剝落鋼筋外露'
    assert cad['annotations']['target_notes'][0].startswith('No.1：')
    newer = dict(latest, header=dict(latest['header'], 檢測日期='2026-01-01'))
    workspace.save_scan(folder, '最新期', newer)
    assert workspace.load(folder).latest_date() == '2026-01-01'
    assert (folder / '02.brigdedata' / '舊-最新期_2025-06-09.json').is_file()


def test_section_rules_pci_table_and_width_validation():
    from bridgerepair.core import section

    # 1. 實心板梁規則：主梁數量 = 0，大梁高度 = 0
    b = basic()
    b['values']['cad']['主梁型式'] = '實心板梁'
    b['values']['cad']['主梁材質'] = '鋼筋混凝土'
    b['values']['cad']['鄉鎮'] = '土庫鎮'
    vals = summary.list_values('10', b, None, None, None)
    assert vals['girder_count'] == '0' and vals['girder_height'] == '0'
    assert vals['township'] == '土庫鎮' and vals['girder_material'] == '鋼筋混凝土'

    # 2. 預力混凝土 I 型梁：依跨徑自動判讀表 4（Type I ~ VII）
    assert section.max_span_from_text('1@35M+1@35.5M+2@35M') == 35.5
    assert section.match_pci_type_by_span(20.0) == 'Type I'
    assert section.match_pci_type_by_span(25.3) == 'Type II'
    assert section.match_pci_type_by_span(30.0) == 'Type III'
    assert section.match_pci_type_by_span(35.5) == 'Type IV'
    assert section.match_pci_type_by_span(40.0) == 'Type V'
    assert section.match_pci_type_by_span(45.0) == 'Type VI'

    spec = section.build_pci_spec(35.5, 1.95)
    assert spec['type'] == 'Type IV' and spec['GTF'] == 110 and spec['GBF'] == 67 and spec['GHT'] == 195.0
    txt = section.format_pci_dimensions(spec)
    parsed = section.parse_pci_dimensions(txt)
    assert parsed is not None and parsed['type'] == 'Type IV' and parsed['GHT'] == 195.0 and parsed['F2'] == 23.5

    # 3. 斷面寬度分配不得超過全寬檢核 ＋ 自動分配
    over = section.compute_section_model({
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'full_width': '8.5', 'width_min': '7.5', 'girder_count': '3',
        'girder_height': '1.2', 'girder_width': '0.5', 'cantilever_width': '1.5', 'inner_slab_width': '3.0',
    })
    assert over.exceeds_full_width and over.allocated_width == 10.5 and over.width_diff == 2.0

    dist = section.auto_distribute_widths(8.5, 3, 0.5, cantilever_width=1.0)
    assert dist == (1.0, 2.5)
    # 由懸臂板寬直接依剩餘長度與梁數換算 (梁間距, 梁間板寬)，且不因進位超寬
    assert section.spacing_from_cantilever(8.5, 3, 0.5, 1.0) == (3.0, 2.5)
    assert section.spacing_from_cantilever(7.9, 3, 1.1, 0.8) == (2.6, 1.5)
    sp7, in7 = section.spacing_from_cantilever(10.0, 7, 0.5, 1.25)
    assert 2 * 1.25 + 7 * 0.5 + 6 * in7 <= 10.0 + 1e-6 and abs(sp7 - (0.5 + in7)) < 1e-6
    assert section.spacing_from_cantilever(8.5, 3, 0.5, 4.0) is None
    ok = section.compute_section_model({
        'girder_type': 'T型梁', 'full_width': '8.5', 'width_min': '7.5', 'girder_count': '3',
        'girder_height': '1.2', 'girder_width': '0.5', 'cantilever_width': '1.0', 'inner_slab_width': '2.5',
        't_haunch_height': '0.25',
    })
    assert not ok.exceeds_full_width and ok.allocated_width == 8.5 and ok.girder_spacing == 3.0

    # 4. 鋼結構 I 型梁分類與主粱材質別名支援
    steel = section.compute_section_model({
        'girder_type': 'I型梁', 'girder_material': '鋼結構',
        'full_width': '10', 'girder_count': '4', 'girder_height': '1.4',
        'girder_width': '0.4', 'girder_spacing': '2.4', 'cantilever_width': '1.2',
    })
    assert steel.kind == section.KIND_STEEL_I and steel.inner_slab_width == 2.0 and not steel.exceeds_full_width

    # 5. 使用者新版表頭（含「主粱材質」、經度在緯度前、參考地標、腐蝕等級、T梁斜板高換行）相容性
    user_heads = [
        '序號', '二代系統ID', '橋梁編號', '鄉鎮', '橋梁名稱', '橋頭GPS經度', '橋頭GPS緯度',
        '跨越物體', '參考地標', '腐蝕等級(碳鋼)', '腐蝕等級(鋅)',
        '主梁型式', '主粱材質', '主梁數量', '大梁高度(m)', '大梁寬度(m)',
        '懸臂板寬(m)', '梁與梁間板寬(m)', 'T梁斜板高\n(假定為45度斜率)', '預力I梁尺寸資料',
    ]
    cmap = repair_list.column_map(user_heads)
    assert cmap['lon'] == 6 and cmap['lat'] == 7 and cmap['crossover'] == 8 and cmap['landmark'] == 9
    assert cmap['corrosion_steel'] == 10 and cmap['corrosion_zinc'] == 11
    assert cmap['girder_material'] == 13 and cmap['t_haunch_height'] == 19 and cmap['pci_dimensions'] == 20
    assert repair_list.column_map(['跨越物體', '所在地標', '腐蝕等級（碳鋼）', '腐蝕等級（鋅）']) == {
        'crossover': 1, 'landmark': 2, 'corrosion_steel': 3, 'corrosion_zinc': 4,
    }
    idx_cross = repair_list.TEMPLATE_HEADERS.index('跨越物體')
    assert repair_list.TEMPLATE_HEADERS[idx_cross + 1:idx_cross + 4] == (
        '參考地標', '腐蝕等級(碳鋼)', '腐蝕等級(鋅)'
    )

    # 6. 參考地標與腐蝕等級自動讀取與 cad.json 同步
    b_lm = basic()
    b_lm['values']['cad']['參考地標'] = '台17線旁北港溪堤防'
    b_lm['values']['cad']['腐蝕等級(碳鋼)'] = 'C4'
    b_lm['values']['cad']['腐蝕等級(鋅)'] = 'C3'
    v_lm = summary.list_values('10', b_lm, None, None, None)
    assert v_lm['landmark'] == '台17線旁北港溪堤防'
    assert v_lm['corrosion_steel'] == 'C4' and v_lm['corrosion_zinc'] == 'C3'
    cad_lm = summary.cad_data(
        '10', b_lm, None, None,
        excel_values={'landmark': '人工補充地標', 'corrosion_steel': 'C5', 'corrosion_zinc': 'C4'},
    )
    assert cad_lm['bridge']['參考地標'] == '人工補充地標'
    assert cad_lm['bridge']['腐蝕等級(碳鋼)'] == 'C5'
    assert cad_lm['bridge']['腐蝕等級(鋅)'] == 'C4'

    # 7. 條件式斷面輸出：T型梁不列 I 型梁資料、預力 I 型梁不列 T 梁斜板高、實心板梁除板厚外其餘大梁資料不輸出
    cad_solid = summary.cad_data('10', b, None, None, excel_values={'deck': '0.4'})
    assert cad_solid['dimensions']['deck'] == '0.4'
    for omit in ('girder_count', 'girder_height', 'girder_width', 'girder_spacing',
                 'cantilever_width', 'inner_slab_width', 't_haunch_height', 'pci_dimensions'):
        assert omit not in cad_solid['dimensions']
        assert omit not in cad_solid['cad_geometry']['lower']
    assert 'pci_spec_cm' not in cad_solid['cad_geometry']['lower']
    assert 'girder_width' not in cad_solid['cad_geometry']['section_model']

    cad_t = summary.cad_data('10', basic(), None, None, excel_values={
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 't_haunch_height': '0.25',
    })
    assert 't_haunch_height' in cad_t['dimensions'] and 'pci_dimensions' not in cad_t['dimensions']
    assert 'pci_spec_cm' not in cad_t['cad_geometry']['lower']
    assert 'pci_spec_cm' not in cad_t['cad_geometry']['section_model']

    cad_pci = summary.cad_data('10', basic(), None, None, excel_values={
        'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_height': '1.7',
    })
    assert 'pci_dimensions' in cad_pci['dimensions'] and 't_haunch_height' not in cad_pci['dimensions']
    assert 't_haunch_height' not in cad_pci['cad_geometry']['lower']
    assert 't_haunch_height' not in cad_pci['cad_geometry']['section_model']

    cad_steel = summary.cad_data('10', basic(), None, None, excel_values={
        'girder_type': 'I型梁', 'girder_material': '鋼結構', 'girder_height': '1.4',
    })
    assert 't_haunch_height' not in cad_steel['dimensions'] and 'pci_dimensions' not in cad_steel['dimensions']


def test_widened_segmented_section_and_girder_origin():
    """方案 B：同型／異型擴建分段（2+3、0+3、1+3+1）、非對稱左右懸臂換算、主梁起始點標註與 cad.json 輸出。"""
    from bridgerepair.core import section

    assert section.parse_section_group('2+3') == [2, 3]
    assert section.parse_section_group(' 1＋3＋1 ') == [1, 3, 1]
    assert section.parse_section_group('0+3') == [0, 3]
    assert section.parse_section_group('5') == []

    # 非對稱懸臂換算：段寬 4.0m、2 支梁寬 0.5m、左外懸臂 0.8m、右內懸臂(靠縫) 0.2m → 內板寬 = 4.0-0.8-0.2-1.0 = 2.0，中心距 = 2.5
    assert section.spacing_from_cantilevers(4.0, 2, 0.5, 0.8, 0.2) == (2.5, 2.0)

    # 1. 同型擴建 2+3（左 2 支 T 梁 + 縫 0.05m + 右 3 支 T 梁），測試左起／右起／各段自訂標註
    spec = section.build_default_widened_spec(
        [2, 3], 10.05,
        {'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'deck': '0.25', 'girder_height': '1.2', 'girder_width': '0.5'},
        joint_width=0.05, origin=section.ORIGIN_LEFT,
    )
    spec['segments'][0].update({'width': '4.0', 'left_cantilever': '0.8', 'right_cantilever': '0.2', 'inner_slab_width': '2.0', 'girder_spacing': '2.5'})
    spec['segments'][1].update({'width': '6.0', 'left_cantilever': '0.2', 'right_cantilever': '0.8', 'inner_slab_width': '1.75', 'girder_spacing': '2.25'})

    m_left = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'section_group': '2+3', 'widened_section': section.format_widened_spec(spec),
    })
    assert m_left.is_widened and not m_left.exceeds_full_width and len(m_left.segments) == 2
    assert m_left.segments[0].x_offset == 0.0 and abs(m_left.segments[1].x_offset - 4.05) < 1e-4
    assert m_left.girder_labels == ['G1', 'G2', 'G3', 'G4', 'G5']
    assert m_left.segments[0].girder_labels == ['G1', 'G2'] and m_left.segments[1].girder_labels == ['G3', 'G4', 'G5']
    # T 梁懸臂側垂直（無斜板）、面向梁間板側才採 45° 斜板（含擴建接縫兩側邊梁）
    g_flat = m_left.flat_girders_cad()
    assert [(g['label'], g['left_haunch'], g['right_haunch']) for g in g_flat] == [
        ('G1', False, True),   # 段1左邊梁：左懸臂直、右內側斜板
        ('G2', True, False),   # 段1右邊梁：左內側斜板、右靠縫懸臂直
        ('G3', False, True),   # 段2左邊梁：左靠縫懸臂直、右內側斜板
        ('G4', True, True),    # 段2內梁：雙側斜板
        ('G5', True, False),   # 段2右邊梁：左內側斜板、右懸臂直
    ]

    # 右起連續編號：最右為 G1，由左到右顯示 G5, G4 | G3, G2, G1
    spec_r = section.apply_girder_numbering(spec, section.ORIGIN_RIGHT)
    m_right = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁',
        'section_group': '2+3', 'widened_section': section.format_widened_spec(spec_r),
    })
    assert m_right.girder_labels == ['G5', 'G4', 'G3', 'G2', 'G1']

    # 各段自訂前綴與起號：左擴段 擴G1, 擴G2 ｜ 原橋 G1, G2, G3
    spec_c = dict(spec, girder_origin=section.ORIGIN_CUSTOM)
    spec_c['segments'] = [dict(s) for s in spec['segments']]
    spec_c['segments'][0].update({'label_prefix': '擴G', 'label_start': 1, 'label_direction': 'left'})
    spec_c['segments'][1].update({'label_prefix': 'G', 'label_start': 1, 'label_direction': 'left'})
    m_cust = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁',
        'section_group': '2+3', 'widened_section': section.format_widened_spec(spec_c),
    })
    assert m_cust.girder_labels == ['擴G1', '擴G2', 'G1', 'G2', 'G3']

    # 2. 異型擴建 0+3（左段實心板梁 + 右段預力I梁）＋ cad.json 輸出驗證
    spec_mix = section.build_default_widened_spec(
        [0, 3], 10.05,
        {'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'deck': '0.25', 'distribution': '1@30M'},
    )
    spec_mix['segments'][0].update({'width': '3.0', 'girder_type': '實心板梁', 'deck': '0.35'})
    spec_mix['segments'][1].update({'width': '7.0', 'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_height': '1.7'})
    cad_mix = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '10.05', 'distribution': '1@30M', 'girder_type': 'I型梁', 'girder_material': '預力混凝土',
        'section_group': '0+3', 'widened_section': section.format_widened_spec(spec_mix),
    })
    assert cad_mix['cad_geometry']['lower']['is_widened'] is True
    segs_cad = cad_mix['cad_geometry']['lower']['segments']
    assert len(segs_cad) == 2 and segs_cad[0]['kind'] == section.KIND_SOLID_SLAB and 'girder_width' not in segs_cad[0]
    assert segs_cad[1]['kind'] == section.KIND_PCI and segs_cad[1]['pci_spec_cm']['type'] == 'Type III'
    assert len(cad_mix['cad_geometry']['lower']['joints']) == 1
    assert [g['label'] for g in cad_mix['cad_geometry']['lower']['girders']] == ['G1', 'G2', 'G3']

    # 3. 擴建線索偵測
    _, latest = scans()
    latest['rows'][0]['location'] = '左側擴建'
    assert summary.detect_widened_hints(latest)

    # 4. 擴建分組「鎖定梁間距 → 推算段寬」核心公式與三種欄杆型式（塊狀／紐澤西／穿透式）
    assert section.width_from_dimensions(2, 0.5, 0.6, 0.15, 1.7) == 3.45
    assert section.width_from_spacing(2, 0.5, 0.6, 0.15, 2.2) == (3.45, 1.7)
    assert section.width_from_spacing(1, 0.5, 0.6, 0.2, 0.0) == (1.3, 0.0)
    assert section.width_from_spacing(2, 0.5, 0.6, 0.15, 0.3) is None  # 間距小於大梁寬

    assert section.normalize_railing_type('') == section.RAILING_BLOCK
    assert section.normalize_railing_type('紐澤西護欄') == section.RAILING_NEW_JERSEY
    assert section.normalize_railing_type('NJ') == section.RAILING_NEW_JERSEY
    assert section.normalize_railing_type('穿透式護欄') == section.RAILING_OPEN
    assert section.normalize_railing_type('鋼管欄杆') == section.RAILING_OPEN
    assert '欄杆型式' in repair_list.TEMPLATE_HEADERS
    assert repair_list.column_map(['欄杆型式', '護欄高度(m)']) == {'railing_type': 1, 'railing': 2}

    cad_nj = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '8.5', 'girder_type': 'T型梁', 'railing_type': '紐澤西護欄', 'railing': '1.05',
    })
    assert cad_nj['cad_geometry']['upper']['railing_type'] == '紐澤西護欄'
    assert cad_nj['cad_geometry']['section_model']['railing_type'] == '紐澤西護欄'
