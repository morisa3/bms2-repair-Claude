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
    # 同填報助手：前期觀測劣化以前期為主（前期敘述、前期 U=2、前期年份 112）；
    # 方案 1：本期 U=2→U=3 跨欄升級時，原紀錄維持於 prior2，升級項目同步記入 new3（最新期年份 114）
    assert 'S1主梁' in values['prior2'] or '主梁' in values['prior2']
    assert '(112年)' in values['prior2'] and values['prior3'] == '無'
    assert '護欄' in values['new2']
    assert ('S1主梁' in values['new3'] or '主梁' in values['new3']) and '(114年)' in values['new3']
    # 額外驗證 U=1→U=2 升級記入 new2、U=3→U=4 同屬 U≧3 不重複記入 new3
    from repair.samples import defect as mk_defect
    p_esc = {'header': {'檢測日期': '2024-07-09'}, 'rows': [
        row('橋面板', 'D1', [mk_defect(1, '混凝土剝落鋼筋外露', 'S1橋面板剝落', 1, 'S1')], 'S1'),
        row('橫隔梁', 'B1', [mk_defect(2, '混凝土剝落鋼筋外露', 'S1橫隔梁剝落', 3, 'S1')], 'S1'),
    ]}
    l_esc = {'header': {'檢測日期': '2026-07-05'}, 'rows': [
        row('橋面板', 'D1', [mk_defect(3, '混凝土剝落鋼筋外露', 'S1橋面板剝落', 2, 'S1')], 'S1'),
        row('橫隔梁', 'B1', [mk_defect(4, '混凝土剝落鋼筋外露', 'S1橫隔梁剝落', 4, 'S1')], 'S1'),
    ]}
    v_esc = summary.list_values('99', basic(), l_esc, p_esc, [])
    assert '橋面板' in v_esc['new2'] and '(115年)' in v_esc['new2']
    assert '橫隔梁' in v_esc['prior3'] and v_esc['new3'] == '無'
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
    from bridgerepair.core import girder_specs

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
    assert girder_specs.match_pci_type_by_span(20.0) == 'Type I'
    assert girder_specs.match_pci_type_by_span(25.3) == 'Type II'
    assert girder_specs.match_pci_type_by_span(30.0) == 'Type III'
    assert girder_specs.match_pci_type_by_span(35.5) == 'Type IV'
    assert girder_specs.match_pci_type_by_span(40.0) == 'Type V'
    assert girder_specs.match_pci_type_by_span(45.0) == 'Type VI'

    spec = girder_specs.build_pci_spec(35.5, 1.95)
    assert spec['type'] == 'Type IV' and spec['GTF'] == 110 and spec['GBF'] == 67 and spec['GHT'] == 195.0
    txt = girder_specs.format_pci_dimensions(spec)
    parsed = girder_specs.parse_pci_dimensions(txt)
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
    from bridgerepair.core import widened_spec

    assert widened_spec.parse_section_group('2+3') == [2, 3]
    assert widened_spec.parse_section_group(' 1＋3＋1 ') == [1, 3, 1]
    assert widened_spec.parse_section_group('0+3') == [0, 3]
    assert widened_spec.parse_section_group('5') == []

    # 非對稱懸臂換算：段寬 4.0m、2 支梁寬 0.5m、左外懸臂 0.8m、右內懸臂(靠縫) 0.2m → 內板寬 = 4.0-0.8-0.2-1.0 = 2.0，中心距 = 2.5
    assert section.spacing_from_cantilevers(4.0, 2, 0.5, 0.8, 0.2) == (2.5, 2.0)

    # 1. 同型擴建 2+3（左 2 支 T 梁 + 縫 0.05m + 右 3 支 T 梁），測試左起／右起／各段自訂標註
    spec = widened_spec.build_default_widened_spec(
        [2, 3], 10.05,
        {'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'deck': '0.25', 'girder_height': '1.2', 'girder_width': '0.5'},
        joint_width=0.05, origin=widened_spec.ORIGIN_LEFT,
    )
    spec['segments'][0].update({'width': '4.0', 'left_cantilever': '0.8', 'right_cantilever': '0.2', 'inner_slab_width': '2.0', 'girder_spacing': '2.5'})
    spec['segments'][1].update({'width': '6.0', 'left_cantilever': '0.2', 'right_cantilever': '0.8', 'inner_slab_width': '1.75', 'girder_spacing': '2.25'})

    m_left = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'section_group': '2+3', 'widened_section': widened_spec.format_widened_spec(spec),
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
    spec_r = widened_spec.apply_girder_numbering(spec, widened_spec.ORIGIN_RIGHT)
    m_right = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁',
        'section_group': '2+3', 'widened_section': widened_spec.format_widened_spec(spec_r),
    })
    assert m_right.girder_labels == ['G5', 'G4', 'G3', 'G2', 'G1']

    # 各段自訂前綴與起號：左擴段 擴G1, 擴G2 ｜ 原橋 G1, G2, G3
    spec_c = dict(spec, girder_origin=widened_spec.ORIGIN_CUSTOM)
    spec_c['segments'] = [dict(s) for s in spec['segments']]
    spec_c['segments'][0].update({'label_prefix': '擴G', 'label_start': 1, 'label_direction': 'left'})
    spec_c['segments'][1].update({'label_prefix': 'G', 'label_start': 1, 'label_direction': 'left'})
    m_cust = section.compute_section_model({
        'full_width': '10.05', 'girder_count': '5', 'girder_type': 'T型梁',
        'section_group': '2+3', 'widened_section': widened_spec.format_widened_spec(spec_c),
    })
    assert m_cust.girder_labels == ['擴G1', '擴G2', 'G1', 'G2', 'G3']

    # 2. 異型擴建 0+3（左段實心板梁 + 右段預力I梁）＋ cad.json 輸出驗證
    spec_mix = widened_spec.build_default_widened_spec(
        [0, 3], 10.05,
        {'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'deck': '0.25', 'distribution': '1@30M'},
    )
    spec_mix['segments'][0].update({'width': '3.0', 'girder_type': '實心板梁', 'deck': '0.35'})
    spec_mix['segments'][1].update({'width': '7.0', 'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_height': '1.7'})
    cad_mix = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '10.05', 'distribution': '1@30M', 'girder_type': 'I型梁', 'girder_material': '預力混凝土',
        'section_group': '0+3', 'widened_section': widened_spec.format_widened_spec(spec_mix),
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

    assert section.normalize_railing_type('') == section.RAILING_BLOCK_CONTINUOUS
    assert section.normalize_railing_type('紐澤西護欄') == section.RAILING_NJ_A
    assert section.normalize_railing_type('紐澤西護欄(Tpye-A)') == section.RAILING_NJ_A
    assert section.normalize_railing_type('紐澤西護欄(Tpye-B)') == section.RAILING_NJ_B
    assert section.normalize_railing_type('紐澤西護欄(Tpye-A)+單管護欄') == section.RAILING_NJ_A_PIPE
    assert section.normalize_railing_type('紐澤西護欄(Type-B)+單管護欄') == section.RAILING_NJ_B_PIPE
    assert section.normalize_railing_type('NJ') == section.RAILING_NJ_A
    assert section.normalize_railing_type('穿透式護欄') == section.RAILING_OPEN_2PIPE
    assert section.normalize_railing_type('穿透式雙管護欄') == section.RAILING_OPEN_2PIPE
    assert section.normalize_railing_type('穿透式三管護欄') == section.RAILING_OPEN_3PIPE
    assert section.normalize_railing_type('舊式穿透式護欄') == section.RAILING_OPEN_OLD
    assert section.normalize_railing_type('塊狀護欄(連續式)') == section.RAILING_BLOCK_CONTINUOUS
    assert section.normalize_railing_type('塊狀護欄(間隔式)') == section.RAILING_BLOCK_SPACED
    assert len(section.RAILING_TYPES) == 9
    assert '欄杆型式' in repair_list.TEMPLATE_HEADERS and '護欄間隔(m)' in repair_list.TEMPLATE_HEADERS
    assert repair_list.column_map(['欄杆型式', '護欄高度(m)', '護欄間隔(m)']) == {
        'railing_type': 1, 'railing': 2, 'railing_spacing': 3,
    }

    # 紐澤西護欄 Type-A 頂寬依 (全寬 - 淨寬)/2 動態調整（標準 40cm → 頂寬 17.5cm；55cm → 頂寬 32.5cm）
    assert section.nj_type_a_top_width(0.40) == 0.175
    assert section.nj_type_a_top_width(0.55) == 0.325
    cad_nj = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁',
        'railing_type': '紐澤西護欄(Type-A)', 'railing': '1.05',
    })
    assert cad_nj['cad_geometry']['upper']['railing_type'] == '紐澤西護欄(Type-A)'
    assert cad_nj['cad_geometry']['upper']['railing_spec']['base_width_cm'] == 55.0
    assert cad_nj['cad_geometry']['upper']['railing_spec']['top_width_cm'] == 32.5
    assert 'railing_spacing' not in cad_nj['dimensions']

    # 塊狀護欄(間隔式)：預設間隔 0.5m，同步輸出至 cad.json
    cad_sp = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '8.5', 'width_min': '7.8', 'girder_type': 'T型梁',
        'railing_type': '塊狀護欄(間隔式)', 'railing': '0.5',
    })
    assert cad_sp['cad_geometry']['upper']['railing_type'] == '塊狀護欄(間隔式)'
    assert cad_sp['cad_geometry']['upper']['railing_spacing'] == '0.5'
    assert cad_sp['cad_geometry']['upper']['railing_spec']['spacing_m'] == 0.5


def test_diaphragm_deck_plan_and_pier_models_with_cad_export(tmp_path):
    """v1.6：橋面板平面圖（橫隔梁預設規則＋圖 3.2-2 編碼）＋ 4 種橋墩型式與防落設施（梁間預設板寬／懸臂手動寬高）。"""
    from bridgerepair.core import diaphragm, pier, section
    from bridgerepair.core import widened_spec

    # 1. 板橋（實心板梁）：預設無橫隔梁，僅單塊橋面板 1S1
    sec_slab = section.compute_section_model({
        'full_width': '8.0', 'width_min': '7.0', 'girder_type': '實心板梁',
        'girder_count': '0', 'girder_height': '0', 'deck': '0.5', 'distribution': '1@10M',
    })
    plan_slab = diaphragm.compute_deck_plan_model(sec_slab, None, span_index=1, span_count=1, span_lengths=[10.0])
    assert not plan_slab.enabled and plan_slab.diaphragms == []
    assert [sp.code for sp in plan_slab.slab_panels] == ['1S1']

    # 2. T 型梁（3 支主梁、15m）：預設 3 排（起端／跨中／終端），含兩端懸臂＋梁間，最左側懸臂即為 1D1-1（依序 1D1-1~1D1-4）
    sec_t = section.compute_section_model({
        'full_width': '8.5', 'width_min': '7.5', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '3', 'girder_height': '0.9', 'girder_width': '0.3',
        'cantilever_width': '0.9', 'inner_slab_width': '2.7', 't_haunch_height': '0.2', 'distribution': '2@15M',
    })
    plan_t1 = diaphragm.compute_deck_plan_model(sec_t, None, span_index=1, span_count=2, span_lengths=[15.0, 15.0])
    assert plan_t1.enabled and plan_t1.start_support == '橋台 A1' and plan_t1.end_support == '橋墩 P1'
    assert [g.code for g in plan_t1.girders] == ['1G1', '1G2', '1G3']
    r1_diaphs = [d for d in plan_t1.diaphragms if d.row_index == 1]
    assert [(d.code, d.bay_id) for d in r1_diaphs] == [
        ('1D1-1', 'L'), ('1D1-2', '1'), ('1D1-3', '2'), ('1D1-4', 'R'),
    ]
    d_codes = [d.code for d in plan_t1.diaphragms]
    assert '1D2-1' in d_codes and '1D3-4' in d_codes
    assert [sp.code for sp in plan_t1.slab_panels] == ['1S1-1', '1S1-2', '1S2-1', '1S2-2']

    # 切到第 2 跨：編碼自動換為 2G1 / 2D1-1 / 2S1-1，上下支承改為 橋墩 P1 → 橋台 A2
    plan_t2 = diaphragm.compute_deck_plan_model(sec_t, None, span_index=2, span_count=2, span_lengths=[15.0, 15.0])
    assert plan_t2.start_support == '橋墩 P1' and plan_t2.end_support == '橋台 A2'
    assert plan_t2.girders[0].code == '2G1' and any(d.code == '2D1-1' for d in plan_t2.diaphragms)

    # 3. PCI I 型梁（5 支主梁、25m）：預設 5 排，僅梁間有隔梁、兩端懸臂預設無；並驗證 6/7/8 排與舊版 v1 格式相容
    sec_i = section.compute_section_model({
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'I型梁', 'girder_material': '預力混凝土',
        'girder_count': '5', 'girder_height': '1.5', 'girder_width': '1.0',
        'cantilever_width': '0.75', 'inner_slab_width': '1.35', 'distribution': '4@25M',
    })
    plan_i = diaphragm.compute_deck_plan_model(sec_i, None, span_index=1, span_count=4, span_lengths=[25.0] * 4)
    assert plan_i.enabled and len(plan_i.active_row_keys) == 5
    assert all(not d.is_cantilever for d in plan_i.diaphragms)
    assert any(d.code == '1D1-1' for d in plan_i.diaphragms) and any(d.code == '1D5-4' for d in plan_i.diaphragms)

    # 6、7、8 排長跨橫隔梁（例 35m PCI）
    for rc in (6, 7, 8):
        sp_rc = diaphragm.default_diaphragm_spec(sec_i, 35.0, row_count=rc)
        pm_rc = diaphragm.compute_deck_plan_model(sec_i, sp_rc, span_index=1, span_count=7, span_lengths=[35.0] * 7)
        assert pm_rc.row_count == rc and len(pm_rc.active_row_keys) == rc
        assert any(d.code == f'1D{rc}-4' for d in pm_rc.diaphragms)
        assert len({s.band_index for s in pm_rc.slab_panels}) == rc - 1

    # 舊版 v1 固定槽位 JSON 平滑相容轉換
    legacy_v1 = {'v': 1, 'enabled': True, 'rows': ['end_start', 'mid', 'end_end'],
                 'cells': {'end_start': ['1', '2'], 'mid': ['1', '2'], 'end_end': ['1', '2']}}
    pm_v1 = diaphragm.compute_deck_plan_model(sec_t, legacy_v1, span_index=1, span_count=2, span_lengths=[15.0, 15.0])
    assert pm_v1.row_count == 3 and any(d.code == '1D2-2' for d in pm_v1.diaphragms)

    # 4. 橋墩 4 種型式正規化與幾何計算 ＋ 防落設施（梁間寬預設＝板寬、懸臂端手動輸入寬高）
    for pt in pier.PIER_TYPES:
        assert pier.normalize_pier_type(pt) == pt
        sp = pier.default_pier_spec(sec_t, site_pier_type=pt, clearance_m=3.2, has_anti_fall_hint=True)
        sp['left_cant_af_enabled'] = True
        sp['left_cant_af_width_m'] = 0.35
        sp['left_cant_af_height_m'] = 0.45
        sp['right_cant_af_enabled'] = True
        sp['right_cant_af_width_m'] = 0.28
        sp['right_cant_af_height_m'] = 0.42
        pm = pier.compute_pier_model(sec_t, sp, span_count=3)
        assert pm.pier_type == pt and pm.pier_count == 2
        if pt == pier.PIER_PILE_BENT:
            assert len(pm.shafts) >= 3
        elif pt == pier.PIER_MULTI_COL:
            assert len(pm.shafts) >= 2
        else:
            assert len(pm.shafts) == 1
        inner_blks = [b for b in pm.anti_fall_blocks if b.position == 'inner']
        assert len(inner_blks) == 2
        assert abs(inner_blks[0].width - 2.7) < 0.01 and inner_blks[0].uses_default_slab_width
        lc_blk = next(b for b in pm.anti_fall_blocks if b.position == 'left_cant')
        rc_blk = next(b for b in pm.anti_fall_blocks if b.position == 'right_cant')
        assert abs(lc_blk.width - 0.35) < 0.001 and abs(lc_blk.height - 0.45) < 0.001
        assert abs(rc_blk.width - 0.28) < 0.001 and abs(rc_blk.height - 0.42) < 0.001

    # 5. Excel 舊總表自動補欄儲存 ＋ cad.json 輸出 deck_plan 與 pier
    legacy = tmp_path / 'legacy_v16.xlsx'
    make_list(legacy)
    b0 = repair_list.read_list(legacy)[0]
    p_spec = pier.default_pier_spec(sec_t, site_pier_type=pier.PIER_MULTI_COL, clearance_m=3.5, has_anti_fall_hint=True)
    d_spec = diaphragm.default_diaphragm_spec(sec_t, 15.0)
    changed = repair_list.save_manual_edits(legacy, b0, {
        'diaphragm_data': diaphragm.format_diaphragm_spec(d_spec),
        'pier_data': pier.format_pier_spec(p_spec),
    })
    assert changed == 2
    b_re = repair_list.read_list(legacy)[0]
    assert b_re.values['diaphragm_data'] and b_re.values['pier_data']

    cad_out = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '8.5', 'width_min': '7.5', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '3', 'girder_height': '0.9', 'girder_width': '0.3',
        'cantilever_width': '0.9', 'inner_slab_width': '2.7', 'spans': '2', 'distribution': '2@15M',
        'diaphragm_data': b_re.values['diaphragm_data'],
        'pier_data': b_re.values['pier_data'],
    })
    assert cad_out['cad_geometry']['deck_plan']['enabled'] is True
    assert any(d['code'] == '1D1-1' for d in cad_out['cad_geometry']['deck_plan']['diaphragms'])
    assert cad_out['cad_geometry']['pier']['pier_type'] == pier.PIER_MULTI_COL
    assert cad_out['cad_geometry']['pier']['anti_fall']['enabled'] is True

    # 單跨橋梁無橋墩：cad.json 不輸出 pier 區段
    cad_1span = summary.cad_data('10', basic(), None, None, excel_values={
        'full_width': '8.5', 'width_min': '7.5', 'girder_type': 'T型梁',
        'girder_count': '3', 'spans': '1', 'distribution': '1@15M',
    })
    assert 'pier' not in cad_1span['cad_geometry']

    # 6. 擴建分段（3+2）：分離縫（G3~G4）左右拆成兩個獨立懸臂格位（s1R 與 s2L），可分開勾選且絕不跨縫
    spec_w = widened_spec.build_default_widened_spec(
        [3, 2], 11.9,
        {'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'full_width': '11.9', 'deck': '0.25',
         'girder_height': '1.0', 'girder_width': '0.3'},
    )
    spec_w['segments'][0]['width'] = 7.8
    spec_w['segments'][0]['left_cantilever'] = 1.0
    spec_w['segments'][0]['right_cantilever'] = 0.5
    spec_w['segments'][1]['width'] = 4.05
    spec_w['segments'][1]['left_cantilever'] = 0.45
    spec_w['segments'][1]['right_cantilever'] = 0.60
    sec_w = section.compute_section_model({
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'section_group': '3+2', 'widened_section': widened_spec.format_widened_spec(spec_w),
        'distribution': '1@15M', 'spans': '1',
    })
    bays_w = diaphragm.bay_descriptors_from_section(sec_w)
    bay_ids = [b.bay_id for b in bays_w]
    assert bay_ids == ['L', '1', '2', 's1R', 's2L', '3', 'R']
    b_s1r = next(b for b in bays_w if b.bay_id == 's1R')
    b_s2l = next(b for b in bays_w if b.bay_id == 's2L')
    assert b_s1r.is_cantilever and b_s1r.is_joint_side and b_s1r.x1 <= 7.801
    assert b_s2l.is_cantilever and b_s2l.is_joint_side and b_s2l.x0 >= 7.849
    # 僅保留 3 根梁右側（s1R）有隔梁、取消 2 根梁左側（s2L）隔梁
    dsp_w = diaphragm.default_diaphragm_spec(sec_w, 15.0)
    for rk in dsp_w['rows']:
        dsp_w['cells'][rk] = [bid for bid in dsp_w['cells'][rk] if bid != 's2L']
    pm_w = diaphragm.compute_deck_plan_model(sec_w, dsp_w, span_index=1, span_count=1, span_lengths=[15.0])
    assert any(d.bay_id == 's1R' for d in pm_w.diaphragms)
    assert not any(d.bay_id == 's2L' for d in pm_w.diaphragms)
    assert [d.code for d in pm_w.diaphragms if d.row_index == 1] == ['1D1-1', '1D1-2', '1D1-3', '1D1-4', '1D1-5', '1D1-6']
    assert [s.code for s in pm_w.slab_panels] == ['1S1-1', '1S1-2', '1S1-3', '1S2-1', '1S2-2', '1S2-3']


def test_zwcad_dxf_and_scr_export(tmp_path):
    """v1.11：ZWCAD 標準版一鍵匯出（.dxf 向量工程圖＋ANSI31 鋼筋外露標註＋標準說明＋.scr 貼圖腳本）。"""
    import ezdxf
    from PIL import Image
    from bridgerepair.core import cad_export
    from bridgerepair.core.annotations import VIEW_PIER, VIEW_PLAN, VIEW_SECTION, DefectAnnotation

    folder = folders.ensure(tmp_path / '04.測試橋')
    Image.new('RGB', (800, 600), 'green').save(folder / folders.LOCATION / workspace.LOCATION_FILE)
    Image.new('RGB', (800, 600), 'gray').save(folder / folders.OTHER / 'S1橋面板_混凝土剝落鋼筋外露.jpg')
    Image.new('RGB', (600, 800), 'blue').save(folder / folders.OTHER / 'P1墩柱_鋼筋外露.jpg')

    data = workspace.load(folder)
    selected = workspace.collect_other_photos(folder)
    assert len(selected) == 2
    assert any(p['cad_caption'] == '%%US1橋面板 混凝土剝落鋼筋外露' for p in selected)

    excel_vals = {
        'spans': '2', 'length': '30', 'distribution': '2@15M',
        'full_width': '9.5', 'width_min': '8.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '1.0', 'girder_width': '0.35',
        'cantilever_width': '0.8', 'inner_slab_width': '2.1', 't_haunch_height': '0.2',
        'deck': '0.25', 'railing': '0.9', 'height_now': '3.5',
        'lat': '23.720480', 'lon': '120.354034',
    }
    anns = [
        DefectAnnotation(id='ann_001', view=VIEW_PLAN, span_index=1, x=2.0, y=4.5, width=1.5, height=0.8,
                         target_no='No.1', component_code='1S1-2'),
        DefectAnnotation(id='ann_002', view=VIEW_SECTION, span_index=1, x=7.2, y=0.4, width=1.0, height=0.5,
                         side='R', target_no='No.2', component_code='1G4'),
        DefectAnnotation(id='ann_003', view=VIEW_PIER, span_index=1, x=1.5, y=1.2, width=0.8, height=0.6,
                         side='L', target_no='No.3', component_code='P1'),
    ]
    res = cad_export.export_zwcad_package(
        data, '測試橋', excel_vals,
        export_dir=folder / folders.BASIC / cad_export.EXPORT_SUBDIR,
        scale=100, annotations=anns,
    )
    assert res.dxf_path.is_file() and res.attach_scr_path is None and res.template_scr_path.is_file()
    assert res.has_location and res.photo_count == 2 and res.annotation_count == 3

    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    hatches = [e for e in msp if e.dxftype() == 'HATCH']
    pat = sorted(h.dxf.pattern_name for h in hatches if not h.dxf.solid_fill)
    assert pat == ['ANSI31', 'ANSI31', 'ANSI37']        # 立面斜線、平面仰視交叉線
    assert sum(1 for h in hatches if h.dxf.solid_fill) == 3   # 每處缺失一個引線端點
    texts = {e.dxf.text for e in msp if e.dxftype() == 'TEXT'}
    assert {'150', '80'} <= texts                        # 平面：缺失本體尺寸（cm，不做距邊界距離標註）
    mtexts = [e.plain_text() for e in msp if e.dxftype() == 'MTEXT']
    assert any('A=1.5m*0.8m=1.20m²' in m for m in mtexts)
    assert any('A=1m*0.5m=0.50m²' in m for m in mtexts)
    assert any('A=0.8m*0.6m=0.48m²' in m for m in mtexts)
    # v1.14：位置圖與照片直接內嵌為 IMAGE，尺寸寫死在框內（不靠 .scr -IMAGE 比例）
    images = list(msp.query('IMAGE'))
    assert len(images) == 3
    assert all(e.dxf.layer == cad_export.PHOTO_LAYER for e in images)
    for img in images:   # 相對路徑：以 DXF 所在資料夾為基準
        fn = img.image_def.dxf.filename
        assert fn.startswith('images\\') and (res.dxf_path.parent / fn.replace('\\', '/')).is_file()
    assert doc.header.get('$INSUNITS') == 5
    assert doc.styles.get(cad_export.TEXT_STYLE).dxf.font == 'kaiu.ttf'
    assert all(e.dxf.style == cad_export.TEXT_STYLE for e in msp if e.dxftype() in ('TEXT', 'MTEXT'))
    assert not any('%%U' in e.text for e in msp if e.dxftype() == 'MTEXT')
    tpl_txt = res.template_scr_path.read_bytes().decode('cp950')
    assert '-INSERT' in tpl_txt and 'CMDDIA\r\n0' in tpl_txt
    # 插入範本後改寫本次圖片連結為 DXF 實際位置（images\\{時間戳記}_ 開頭），再重新載入
    assert 'ACAD_IMAGE_DICT' in tpl_txt and 'entmod' in tpl_txt and '_Reload' in tpl_txt
    assert tpl_txt.index('-INSERT') < tpl_txt.index('ACAD_IMAGE_DICT') < tpl_txt.index('-LAYER')
    assert f'"{res.block_name}={res.dxf_path}"' in tpl_txt
    assert '"_.ERASE"' in tpl_txt and cad_export.FRAME_LAYER in tpl_txt
    assert not (res.export_dir / cad_export.LEGACY_ATTACH_SCR_NAME).exists()


def test_leader_callouts_group_same_number(tmp_path):
    """v2.6.008：缺失以引線標註於圖面右側，同編號共用一則說明與一條引線，數量合併算式。"""
    import ezdxf
    from bridgerepair.core import cad_export
    from bridgerepair.core.annotations import VIEW_PLAN, VIEW_SIDE_LEFT, DefectAnnotation

    folder = folders.ensure(tmp_path / '04.引線橋')
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '12', 'full_width': '8', 'girder_type': 'T型梁', 'girder_count': '3',
        'girder_height': '0.9', 'girder_width': '0.35', 'cantilever_width': '0.8', 'inner_slab_width': '2.5',
        'deck': '0.2', 'railing': '0.9',
    }
    anns = [DefectAnnotation(id=f'a{i}', view=VIEW_PLAN, span_index=1, x=1.0 + i * 1.5, y=3.0, width=0.5,
                             height=0.5, target_no='No.4', component_code='S1橋面板') for i in range(5)]
    anns.append(DefectAnnotation(id='side', view=VIEW_SIDE_LEFT, span_index=1, x=2.0, y=0.1, width=1.0,
                                 height=0.3, target_no='No.5'))
    assert cad_export.group_quantity_formula(anns[:5]) == 'A=0.5m*0.5m*5=1.25m²'
    res = cad_export.export_zwcad_package(data, '引線橋', excel_vals, export_dir=tmp_path / 'out',
                                          scale=100, annotations=anns, include_photos=False,
                                          include_location=False)
    msp = ezdxf.readfile(str(res.dxf_path)).modelspace()
    mt = [e for e in msp if e.dxftype() == 'MTEXT' and 'No.4' in e.plain_text()]
    assert len(mt) == 1
    txt = mt[0].plain_text()
    assert txt.startswith('No.4') and 'A=0.5m*0.5m*5=1.25m²' in txt and '維修位置:S1橋面板' in txt
    # v2.12：通則說明不再混入未繪出缺失明細（只輸出「編輯說明」內的通則文字）
    assert not any('No.5' in e.plain_text() for e in msp if e.dxftype() == 'MTEXT')
    assert sum(1 for e in msp if e.dxftype() == 'HATCH' and e.dxf.solid_fill) == 5
    # 引線：每處一條垂直落線到同一條水平線
    x_txt = mt[0].dxf.insert[0]
    rails = [e for e in msp if e.dxftype() == 'LINE' and e.dxf.layer == '1'
             and abs(e.dxf.start[1] - e.dxf.end[1]) < 1e-9 and abs(e.dxf.end[0] - x_txt) < 0.3]
    assert len(rails) == 1
    rail_y = rails[0].dxf.start[1]
    # 引線止於文字左側，高度在「No.4」那一行的中間
    th = cad_export.CALLOUT_TEXT_H
    assert rails[0].dxf.end[0] < x_txt and abs(mt[0].dxf.insert[1] - th / 2 - rail_y) < 1e-6
    drops = [e for e in msp if e.dxftype() == 'LINE' and e.dxf.layer == '1'
             and abs(e.dxf.start[0] - e.dxf.end[0]) < 1e-9 and abs(e.dxf.end[1] - rail_y) < 1e-9]
    assert len(drops) == 5
    # 有引線說明的圖面，預設排版右側預留文字寬度
    from bridgerepair.core import sheet_layout
    from bridgerepair.core import layout_catalog
    kinds = sheet_layout.callout_block_kinds(anns)
    assert kinds == (sheet_layout.BLOCK_PLAN_LOWER, sheet_layout.BLOCK_SIDE_LEFT)
    plain = layout_catalog.build_default_layout(full_width_m=8, span_length_m=12)
    wide = layout_catalog.build_default_layout(full_width_m=8, span_length_m=12, callout_kinds=kinds)
    lo = sheet_layout.BLOCK_PLAN_LOWER
    assert abs((wide.block_of(lo).width - plain.block_of(lo).width) - sheet_layout.CALLOUT_RESERVE_W_M) < 1e-6
    sec = sheet_layout.BLOCK_SECTION
    assert wide.block_of(sec).width == plain.block_of(sec).width


def test_section_detail_partial_cross_section(tmp_path):
    """v2.6.009：主梁、橋面板修復示意圖（橫斷面局部＋垂直截斷線，H、h 可設定並保存）。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.section import compute_section_model

    ev = {'spans': '1', 'length': '12', 'full_width': '8', 'girder_type': 'T型梁', 'girder_count': '3',
          'girder_height': '0.9', 'girder_width': '0.35', 'cantilever_width': '0.8', 'inner_slab_width': '2.5',
          'deck': '0.2', 'railing': '0.9'}
    sec = compute_section_model(ev)
    cx0, bw, cut = cad_export.section_detail_cut_x(sec)
    assert abs(cx0 - 0.975) < 1e-6 and abs(bw - 0.35) < 1e-6 and cx0 + bw / 2 < cut < cx0 + 2.5
    plan = layout_catalog.build_default_layout(full_width_m=8, span_length_m=12)
    assert plan.block_of(sl.BLOCK_SECTION_DETAIL) is None   # 預設不放，需要時由圖面清單插入
    cat = {i.key: i for i in layout_catalog.drawing_catalog(1, [])}
    blk = layout_catalog.place_drawing(plan, cat[sl.BLOCK_SECTION_DETAIL], 0, context={'full_width_m': 8, 'girder_height_m': 0.9})
    plan.detail_h_girder_cm, plan.detail_h_slab_cm = 20, 12
    rt = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    assert (rt.detail_h_girder_cm, rt.detail_h_slab_cm) == (20, 12)
    assert sl.SheetLayoutPlan.from_dict({'blocks': []}).detail_h_girder_cm == sl.DEFAULT_DETAIL_H_CM

    folder = folders.ensure(tmp_path / '04.詳圖橋')
    res = cad_export.export_zwcad_package(workspace.load(folder), '詳圖橋', ev, export_dir=tmp_path / 'o',
                                          layout_plan=plan, include_photos=False, include_location=False)
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    bx, by = plan.block_model_origin(blk)
    inside = [e for e in msp if e.dxftype() == 'LINE'
              and bx <= e.dxf.start[0] <= bx + blk.width and by <= e.dxf.start[1] <= by + blk.height]
    ox = bx + 1.2 * plan.k
    x_cut = ox + cut * sl.DETAIL_MAG
    # v4.10.001：示意圖要有護欄與橋面板輪廓（圖層 4），不只截斷線
    y_top = max(max(e.dxf.start[1], e.dxf.end[1]) for e in inside if e.dxf.layer == '4')
    y_bot = min(min(e.dxf.start[1], e.dxf.end[1]) for e in inside if e.dxf.layer in ('2', '4'))
    assert abs((y_top - y_bot) - cad_export.detail_section_height(sec) * sl.DETAIL_MAG) < 1e-6
    assert inside and max(max(e.dxf.start[0], e.dxf.end[0]) for e in inside) <= x_cut + 1e-6
    mt = [e.plain_text() for e in msp if e.dxftype() == 'MTEXT']
    assert any('H平均20cm、h平均12cm' in t.replace('\n', '') for t in mt)
    texts = {e.dxf.text for e in msp if e.dxftype() == 'TEXT'}
    assert {'H', 'h', '35', '80'} <= texts and any('修復示意圖' in t for t in texts)
    assert sum(1 for e in msp if e.dxftype() == 'HATCH' and e.dxf.pattern_name == 'ANSI31') >= 3


def test_plan_support_bands_flush_with_full_width():
    """v2.6.010：上／下構平面圖的橋墩帽梁投影帶與支承帶寬＝全寬，不左右外凸（DXF）。"""
    import ezdxf
    from bridgerepair.core import cad_export, diaphragm, section

    ev = {'spans': '2', 'length': '30', 'full_width': '8', 'girder_type': 'T型梁', 'girder_count': '3',
          'girder_height': '0.9', 'girder_width': '0.35', 'cantilever_width': '0.8', 'inner_slab_width': '2.5',
          'deck': '0.2', 'railing': '0.9'}
    sec = section.compute_section_model(ev)
    pm = diaphragm.compute_deck_plan_model(sec, None, span_index=2, span_count=2, span_lengths=[15, 15],
                                           pier_cap_short_m=1.2)
    assert '墩' in pm.start_support or 'P' in pm.start_support
    for fn in (cad_export._draw_deck_plan, cad_export._draw_deck_plan_upper):
        doc = ezdxf.new('R2010', setup=True)
        msp = doc.modelspace()
        fn(msp, pm, 0.0, 0.0, [], scale=100, k=1.0)
        xs = [x for e in msp.query('LWPOLYLINE') if e.dxf.layer in ('5', '4') for x, _y in e.get_points('xy')]
        assert xs and min(xs) >= -1e-6 and max(xs) <= 8.0 + 1e-6, fn.__name__


def test_sheet_layout_and_multipage_dxf_export(tmp_path):
    """v1.12：出圖排版模型（79.4×55.4m @ 1:100 圖框鎖定、重疊/超出檢核、多頁 S-1/S-1a 匯出與持久化）。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog

    # 1. 單跨橋梁不應出現橋墩區塊；多跨長橋於 1:50 自動分頁
    p1 = layout_catalog.build_default_layout(
        full_width_m=9.0, span_length_m=12.0, span_count=1, photo_count=2, annotation_count=1, scale=100,
    )
    assert p1.block_of(sheet_layout.BLOCK_PIER) is None
    assert p1.sheet_width_m == 79.4 and p1.sheet_height_m == 55.4

    p2 = layout_catalog.build_default_layout(
        full_width_m=12.0, span_length_m=30.0, span_count=3, photo_count=4, annotation_count=2, scale=50,
    )
    assert p2.block_of(sheet_layout.BLOCK_PIER) is not None
    assert p2.page_count >= 2
    assert p2.sheet_width_m == 39.7 and p2.sheet_height_m == 27.7

    # 2. 超出圖框與區塊重疊偵測
    sec_blk = p1.block_of(sheet_layout.BLOCK_SECTION)
    loc_blk = p1.block_of(sheet_layout.BLOCK_LOCATION)
    assert sec_blk is not None and loc_blk is not None
    sec_blk.x, sec_blk.y = loc_blk.x, loc_blk.y
    issues = p1.check_issues()
    assert any('重疊' in s for s in issues)
    sec_blk.x = -5.0
    assert any('超出有效圖框' in s for s in p1.check_issues())

    # 3. 儲存與還原 sheet_layout.json
    folder = folders.ensure(tmp_path / '05.排版橋')
    sec_blk.page = 1
    sec_blk.x, sec_blk.y = 3.0, 10.0
    p1.page_count = 2
    sheet_layout.save_sheet_layout(folder, p1)
    loaded = sheet_layout.load_sheet_layout(folder)
    assert loaded is not None and loaded.page_count == 2
    assert loaded.block_of(sheet_layout.BLOCK_SECTION).page == 1

    # 4. 依排版計畫匯出多頁 DXF（包含 S-1 與 S-1a 圖框）
    excel_vals = {
        'spans': '1', 'length': '12', 'distribution': '1@12M',
        'full_width': '9.0', 'width_min': '8.0',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '0.9', 'girder_width': '0.35',
        'cantilever_width': '0.7', 'inner_slab_width': '2.0',
        'deck': '0.25', 'railing': '0.85',
    }
    res = cad_export.export_zwcad_package(
        workspace.load(folder), '排版橋', excel_vals,
        export_dir=folder / folders.BASIC / cad_export.EXPORT_SUBDIR,
        layout_plan=loaded,
    )
    assert res.page_count == 2 and res.dxf_path.is_file()
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    assert doc.header.get('$INSUNITS') == 5
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert 'S-5' in texts and 'S-5a' in texts   # 資料夾編號 05 → 標準圖框第 5 欄
    assert any('修復示意圖(一)' in t for t in texts) and any('修復示意圖(二)' in t for t in texts)
    assert res.sheet_no == 5
    tpl = res.template_scr_path.read_bytes().decode('cp950')
    x5, y5 = cad_export.frame_insert_point(5)
    assert f'{x5:.4f},{y5:.4f}' in tpl and abs(x5 - (4 * 88.7 - 0.6026)) < 1e-6

    # 5. v1.13：獨立照片框、更名同步、平面圖 90° 旋轉、上/下構平面與左/右側視圖可自選插入
    p3 = layout_catalog.build_default_layout(
        full_width_m=9.0, span_length_m=14.0, span_count=1,
        photos=[
            {'filename': 'A.jpg', 'caption': '舊標題A'},
            {'filename': 'B.jpg', 'caption': '舊標題B'},
        ],
        scale=100,
    )
    ph_blks = p3.blocks_of(sheet_layout.BLOCK_PHOTO)
    assert len(ph_blks) == 2 and ph_blks[0].width == 15.0
    # 模擬 05.otherPic 更名 A.jpg → A_新名.jpg
    sheet_layout.sync_photo_blocks(p3, [
        {'filename': 'A_新名.jpg', 'caption': 'A 新名'},
        {'filename': 'B.jpg', 'caption': '舊標題B'},
    ])
    assert any('A 新名' in b.label for b in p3.blocks_of(sheet_layout.BLOCK_PHOTO))

    # 旋轉上構平面 90° 並啟用左側視圖、隱藏橫斷面
    up_blk = p3.block_of(sheet_layout.BLOCK_PLAN_UPPER)
    sl_blk = p3.block_of(sheet_layout.BLOCK_SIDE_LEFT)
    sec_blk3 = p3.block_of(sheet_layout.BLOCK_SECTION)
    assert up_blk is not None and sl_blk is not None and sec_blk3 is not None
    w0, h0 = up_blk.effective_size()
    up_blk.rotate_90()
    assert up_blk.rotation == 90 and up_blk.effective_size() == (h0, w0)
    sl_blk.visible = True
    sec_blk3.visible = False

    res3 = cad_export.export_zwcad_package(
        workspace.load(folder), '旋轉側視橋', excel_vals,
        export_dir=folder / folders.BASIC / 'cad_export_v113',
        layout_plan=p3,
    )
    doc3 = ezdxf.readfile(str(res3.dxf_path))
    assert len(doc3.audit().errors) == 0
    inserts = list(doc3.modelspace().query('INSERT'))
    assert any(ins.dxf.name.endswith('-PLAN_UPPER_S1') and abs(ins.dxf.rotation - 90.0) < 0.01 for ins in inserts)
    texts3 = [e.dxf.text for e in doc3.modelspace() if e.dxftype() == 'TEXT']
    assert any('左側視圖' in t for t in texts3)
    assert not any('橫斷面圖' in t for t in texts3)






def test_cad_photo_resolution_detect_and_standardize(tmp_path):
    """v1.14：JFIF 檔頭 72×72 解析度會讓 CAD 照片變超大；偵測並統一為無解析度標準格式（原檔備份）。"""
    from PIL import Image
    from bridgerepair.core import cad_photos

    bad = tmp_path / '05.otherPic' / '06.坑洞.jpg'
    good = tmp_path / '05.otherPic' / '01.橋頭.jpg'
    bad.parent.mkdir(parents=True)
    Image.new('RGB', (2560, 1920), (90, 90, 90)).save(bad, 'JPEG', dpi=(72, 72))
    Image.new('RGB', (2048, 1536), (90, 90, 90)).save(good, 'JPEG')
    assert any('72×72' in s for s in cad_photos.inspect_photo(bad)['issues'])
    assert cad_photos.inspect_photo(good)['issues'] == []

    done = cad_photos.standardize_in_place([bad], tmp_path / 'backup')
    assert done == [bad]
    assert cad_photos.inspect_photo(bad)['issues'] == []
    with Image.open(bad) as im:
        assert max(im.size) == cad_photos.STANDARD_MAX_SIDE
    backups = list((tmp_path / 'backup').rglob('06.坑洞.jpg'))
    assert len(backups) == 1 and cad_photos.inspect_photo(backups[0])['issues']

    # 直式照片放進橫式框：等比縮放置中，不超出框
    dx, dy, w, h = cad_photos.fit_in_box(1200, 1600, 15.0, 11.25)
    assert abs(h - 11.25) < 1e-9 and w < 15.0 and abs(dx - (15.0 - w) / 2) < 1e-9 and dy == 0


def test_layout_locked_to_yellow_frame_and_editable_notes(tmp_path):
    """v2.0：排版鎖定在標準圖框黃色內框；通則說明可修改並存檔；說明框高度依文字長度自動調整。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog

    plan = layout_catalog.build_default_layout(full_width_m=11.9, span_length_m=15.0, photo_count=6, scale=100)
    assert plan.draw_rect == (0.6, 3.97, 78.6, 54.85)
    assert plan.check_issues() == []
    notes = plan.block_of(sheet_layout.BLOCK_NOTES)
    # 拖曳鎖定：拉到黃框外會被夾回框內
    assert plan.clamp_into_frame(notes, -10.0, -10.0) == (0.6, 3.97)
    assert plan.clamp_into_frame(notes, 99.0, 99.0) == (round(78.6 - notes.width, 2), round(54.85 - notes.height, 2))
    notes.x = 78.0
    assert any('超出有效圖框' in s for s in plan.check_issues())
    notes.x = 55.4

    # 長說明文字 → 框高自動加大，往上長、不超出黃框
    h0 = notes.height
    long_note = '說明:\n' + '\n'.join(f'  {i}.' + '本工程施工時應依現地狀況與工地工程司指示辦理，' * 3 for i in range(1, 6))
    plan.notes_text = long_note
    assert sheet_layout.fit_notes_block(plan)
    assert notes.height > h0 and not plan.block_out_of_frame(notes)

    # 存檔還原保留自訂說明
    folder = folders.ensure(tmp_path / '03.說明橋')
    sheet_layout.save_sheet_layout(folder, plan)
    loaded = sheet_layout.load_sheet_layout(folder)
    assert loaded.notes_text == long_note and loaded.general_note == long_note

    vals = {'spans': '1', 'length': '15', 'full_width': '11.9', 'girder_type': 'T型梁', 'girder_count': '5'}
    res = cad_export.export_zwcad_package(
        workspace.load(folder), '說明橋', vals,
        export_dir=folder / folders.BASIC / cad_export.EXPORT_SUBDIR, layout_plan=loaded,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    note_mt = [e for e in doc.modelspace().query('MTEXT') if '本工程施工時應依現地狀況' in e.plain_text()]
    assert len(note_mt) == 1
    nb = loaded.block_of(sheet_layout.BLOCK_NOTES)
    assert all(sheet_layout.text_w(ln, sheet_layout.NOTE_TEXT_H) <= nb.width for ln in note_mt[0].plain_text().split('\n'))      # 已先斷好行，不超出說明框
    # 預設說明（未修改）仍輸出標準文字
    assert sheet_layout.SheetLayoutPlan().general_note == sheet_layout.DEFAULT_GENERAL_NOTE


def test_photo_roots_multi_period_and_group(tmp_path):
    """多個捷徑資料夾＋本期／前期標記：本期優先、分組名稱與工作表相符者優先、捷徑目標可定位。"""
    from bridgerepair.core import photo_roots

    now, prior = tmp_path / '115年拍攝', tmp_path / '114年拍攝'
    (now / '北港' / '02. 19-053 四湖N40 1150119').mkdir(parents=True)
    (now / '斗六' / '05. 19-099 四湖N40 1150120').mkdir(parents=True)      # 不同分組同名橋
    real = tmp_path / '外接硬碟' / 'DCIM_四湖'
    real.mkdir(parents=True)
    (prior / '北港').mkdir(parents=True)
    (prior / '北港' / '02. 19-053 四湖N40 1140105.lnk').write_bytes(lnk_bytes(str(real)))
    (prior / '北港' / '03. 19-054 過港橋').mkdir()

    roots = [str(prior), str(now), str(now), '']
    periods = {str(now): '本期', str(prior): '前期', 'X': '本期', str(tmp_path): '亂寫'}
    assert photo_roots.clean_roots(roots) == [str(prior), str(now)]
    assert photo_roots.clean_periods(periods, roots) == {str(now): '本期', str(prior): '前期'}

    hits = photo_roots.find_bridge_folders(roots, name='四湖N40', sheet='北港待維修橋梁總表', periods=periods)
    assert [m.period for m in hits] == ['本期', '本期', '前期']
    assert hits[0].trail == '北港 › 02. 19-053 四湖N40 1150119'        # 同期別：北港（工作表分組）優先
    assert hits[2].path == real and hits[2].entry.via_link
    assert hits[0].label.startswith('本期：')

    by_code = photo_roots.find_bridge_folders(roots, code='19-054', periods=periods)
    assert [m.entry.name for m in by_code] == ['03. 19-054 過港橋']
    assert photo_roots.find_bridge_folders(roots) == []
    assert photo_roots.find_bridge_folders([str(tmp_path / '不存在')], name='四湖N40') == []


def test_settings_photo_roots_migrate(tmp_path):
    from bridgerepair.ui.settings import Settings

    path = tmp_path / 's.json'
    path.write_text(json.dumps({'shortcut_root': 'D:/照片'}), encoding='utf-8')
    s = Settings.load(path)
    assert s.photo_roots() == ['D:/照片'] and s.photo_sync is True     # 舊版單一資料夾自動沿用
    s.set_photo_roots(['E:/本期', 'D:/照片'], {'E:/本期': '本期', 'Z:/x': '前期'})
    assert s.shortcut_root == 'E:/本期' and s.shortcut_periods == {'E:/本期': '本期'}
    s.save(path)
    again = Settings.load(path)
    assert again.photo_roots() == ['E:/本期', 'D:/照片'] and again.shortcut_periods == {'E:/本期': '本期'}


def test_crack_and_vegetation_annotation_quantities():
    from bridgerepair.core.annotations import (
        DefectAnnotation, REPAIR_TYPE_CRACK, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, summarize_annotations, summary_text,
        VIEW_PLAN,
    )
    from bridgerepair.core.repair_targets import extract_rebar_targets
    items = [
        DefectAnnotation(id='a1', view=VIEW_PLAN, width=1.5, height=0.8),
        DefectAnnotation(id='a2', view=VIEW_PLAN, width=0.15, height=2.4, repair_type=REPAIR_TYPE_CRACK),
        DefectAnnotation(id='a3', view=VIEW_PLAN, width=0.6, height=0.6, repair_type=REPAIR_TYPE_VEG),
        DefectAnnotation(id='a4', view=VIEW_PLAN, width=0.5, height=0.5, repair_type='植生'),
    ]
    assert items[0].quantity == 1.2 and items[1].quantity == 2.4 and items[2].quantity == 1
    assert items[3].repair_type == REPAIR_TYPE_VEG or DefectAnnotation.from_dict(items[3].to_cad_dict()).repair_type == REPAIR_TYPE_VEG
    s = summarize_annotations(items)
    assert s['count'] == 1 and s['all_count'] == 4 and abs(s['total_area_m2'] - 1.2) < 1e-6
    txt = summary_text(items)
    assert '鋼筋外露' in txt and '混凝土裂縫' in txt and '木本植生' in txt
    back = DefectAnnotation.from_dict(items[1].to_cad_dict())
    assert back.repair_type == REPAIR_TYPE_CRACK and back.unit == 'm'
    assert items[0].repair_type == REPAIR_TYPE_REBAR
    scan = {'rows': [
        {'component': '橋面板', 'location': 'S1', 'defects': [
            {'deterioration': '混凝土裂縫', 'fields': {'remark': 'S1/混凝土裂縫(0.3mm*2m)'}}]},
        {'component': '橋台', 'location': 'A1', 'defects': [
            {'deterioration': '植生', 'fields': {'remark': 'A1/木本植生'}}]},
    ]}
    kinds = {t.get('repair_type') for t in extract_rebar_targets(scan)}
    assert REPAIR_TYPE_CRACK in kinds and REPAIR_TYPE_VEG in kinds


def test_abutment_types_ranges_and_height_allocation():
    from bridgerepair.core import abutment as ab
    from bridgerepair.core.section import KIND_SOLID_SLAB, KIND_T_GIRDER, SectionModel
    assert ab.normalize_abutment_type('半重力式') == ab.ABUT_GRAVITY
    assert ab.normalize_abutment_type('半短塊式') == ab.ABUT_STUB
    assert ab.normalize_abutment_type('懸臂式橋台') == ab.ABUT_CANTILEVER
    assert ab.seat_choices('重力式') == (40, 50, 60, 70, 80, 90, 100)
    assert ab.seat_choices('懸臂式') == tuple(range(40, 81, 5))

    sec = SectionModel()
    sec.kind = KIND_T_GIRDER
    sec.girder_height = 1.0
    sec.deck_thickness = 0.2
    g = ab.compute_abutment_model(sec, {'abut_type': '半重力式', 'seat_cm': 73}, clearance_m=3.2)
    assert g.abut_type == ab.ABUT_GRAVITY and abs(g.seat_w - 0.70) < 1e-9      # 吸附至 10cm 級距
    assert abs(g.backwall_w - 0.30) < 1e-9 and abs(g.ledge_proj - 0.10) < 1e-9 and abs(g.ledge_h - 0.40) < 1e-9
    assert abs(g.top_h - 1.15) < 1e-9                                          # H1＝梁高＋支承
    assert abs(g.bearing_h + g.ledge_h + g.remaining_h - g.clearance) < 1e-9    # 支承＋H2＋剩餘＝梁下淨高（自梁底）
    assert abs(g.backwall_face_x - g.seat_w) < 1e-9                             # 端橫隔梁切齊背牆（30cm 旁）
    prof = g.profile()
    assert min(y for _x, y in prof) == -ab.BREAK_DEPTH_M                        # 地面下以折斷線收尾
    assert (g.seat_w, g.seat_y) in prof and (g.seat_w + g.backwall_w, g.backwall_top_y) in prof

    no_bear = ab.compute_abutment_model(sec, {'abut_type': '重力式', 'include_bearing': False, 'ledge_on': False},
                                        clearance_m=3.2)
    assert abs(no_bear.top_h - 1.0) < 1e-9 and not no_bear.ledge_on and \
        abs(no_bear.bearing_h + no_bear.remaining_h - 3.2) < 1e-9

    c = ab.compute_abutment_model(sec, {'abut_type': '懸臂式', 'seat_cm': 90}, clearance_m=4.0)
    assert abs(c.seat_w - 0.80) < 1e-9 and abs(c.backwall_w - 0.35) < 1e-9 and abs(c.ledge_proj - 0.05) < 1e-9
    assert c.seat_label == 'B2+B3' and c.top_label == 'HF5' and c.ledge_label == 'HF4' and c.backwall_label == 'B4'
    assert abs(c.bearing_h + c.ledge_h + c.remaining_h - 4.0) < 1e-9

    slab = SectionModel()
    slab.kind = KIND_SOLID_SLAB
    slab.deck_thickness = 0.45
    s = ab.compute_abutment_model(slab, {'abut_type': '短塊式', 'include_bearing': True}, clearance_m=1.2)
    assert s.is_slab and s.bearing_h == 0 and abs(s.top_h - 0.45) < 1e-9 and not s.ledge_on   # 板厚、不含支承

    raw = ab.format_abutment_spec({'abut_type': '懸臂式', 'seat_cm': 55})
    assert ab.resolve_abutment_spec(sec, raw)['seat_cm'] == 55
    assert ab.compute_abutment_model(sec, raw, clearance_m=3).to_dict()['labels']['seat'] == 'B2+B3'


def test_abutment_backwall_span_extents_pier_cap_and_pci_diaphragm():
    from bridgerepair.core import abutment as ab
    from bridgerepair.core import diaphragm as dg
    from bridgerepair.core import pier as pr
    from bridgerepair.core import section
    from bridgerepair.core.section import KIND_T_GIRDER, SectionModel

    sec = SectionModel()
    sec.kind = KIND_T_GIRDER
    sec.girder_height = 1.0
    sec.deck_thickness = 0.2
    g = ab.compute_abutment_model(sec, {'abut_type': '重力式', 'seat_cm': 60}, clearance_m=3.2)
    # 1. 背牆頂與橋面板頂齊平（H1＋板厚）
    assert abs(g.backwall_top_y - g.superstructure_top_y) < 1e-9
    assert abs(g.backwall_h - (g.top_h + 0.2)) < 1e-9
    nb = ab.compute_abutment_model(sec, {'abut_type': '重力式', 'include_bearing': False}, clearance_m=3.2)
    assert nb.bearing_h == 0 and abs(nb.top_h - 1.0) < 1e-9

    # 2. 帽梁短邊投影長預設＝2×B2；支承參數
    assert abs(ab.default_pier_cap_short_m(g) - 1.2) < 1e-9
    kw = ab.plan_support_kwargs(g)
    assert kw == {'abut_backwall_m': g.backwall_w, 'abut_seat_m': 0.6, 'pier_cap_short_m': 1.2}
    assert ab.plan_support_kwargs(g, 2.0)['pier_cap_short_m'] == 2.0

    full = section.compute_section_model({
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'full_width': '8.5', 'width_min': '7.5',
        'girder_count': '3', 'girder_height': '1.2', 'girder_width': '0.5', 'cantilever_width': '1.0',
        'inner_slab_width': '2.5', 'span_length': '20',
    })
    pm = pr.compute_pier_model(full, None, span_count=2, abut_seat_m=0.6, clearance_m=3.0)
    assert abs(pm.cap_short_m - 1.2) < 1e-9
    cad = pm.to_cad_dict()['cap_beam']
    assert 'long_projection_m' in cad and abs(cad['short_projection_m'] - 1.2) < 1e-9

    # 4. 跨長含背牆：A1 端主梁自背牆前緣起；P1 端伸至墩中心，頭尾隔梁落在支承投影內
    plan = dg.compute_deck_plan_model(full, None, span_index=1, span_count=2, span_lengths=[20.0, 20.0], **kw)
    assert abs(plan.girder_y0_m - g.backwall_w) < 1e-9 and abs(plan.girder_y1_m - 20.0) < 1e-9
    assert abs(plan.start_cap_m - 0.6) < 1e-9 and abs(plan.end_cap_m - 0.6) < 1e-9
    ends = [d for d in plan.diaphragms if d.is_end]
    assert ends
    y_min = min(d.y_center_m for d in ends)
    y_max = max(d.y_center_m for d in ends)
    assert abs(y_min - (plan.girder_y0_m + ends[0].thickness_m / 2)) < 1e-6
    assert abs(y_max - (20.0 - ends[0].thickness_m / 2)) < 1e-6
    assert y_max - ends[0].thickness_m / 2 >= 20.0 - plan.end_cap_m - 1e-9
    p2 = dg.compute_deck_plan_model(full, None, span_index=2, span_count=2, span_lengths=[20.0, 20.0], **kw)
    assert abs(p2.girder_y0_m) < 1e-9 and abs(p2.girder_y1_m - (20.0 - g.backwall_w)) < 1e-9

    # 5. 防落＋橫隔梁總高不超過梁高＋支承高
    assert abs(pr.max_anti_fall_height(2.0, 0.15, 1.6) - 0.55) < 1e-9
    assert pr.max_anti_fall_height(1.0, 0.0, 1.5) == 0.10

    # 6. 預力 I 梁隔梁高＝GHT－BFT
    pci = SectionModel()
    pci.kind = section.KIND_PCI
    pci.pci_spec = {'GHT': 200.0, 'BFT': 20.0}
    assert abs(dg.pci_diaphragm_height_m(pci) - 1.8) < 1e-9


def test_sheet_layout_per_page_drawings_multi_span(tmp_path):
    """多跨橋梁：① 出圖數量 → ② 每頁選擇插入圖面（S1 上構、S2 下構、P2 立面）→ ③ 自動排列 → ④ 確認，並依跨號／墩號出圖。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout as sl
    from bridgerepair.core import layout_arrange
    from bridgerepair.core import layout_catalog

    plan = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=20.0, span_count=3, scale=100)
    assert plan.block_of(sl.BLOCK_PLAN_LOWER).ref_no == 1 and 'S1' in plan.block_of(sl.BLOCK_PLAN_LOWER).label
    cat = {i.key: i for i in layout_catalog.drawing_catalog(3, [])}
    assert {'plan_upper_s2', 'plan_lower_s3', 'pier', 'pier_p2', 'side_left_s3'} <= set(cat)
    assert 'pier_p3' not in cat
    assert cat['pier_p2'].title == 'P2橋墩立面（正面）' and cat['plan_lower_s2'].title == 'S2下構平面'

    # ① 新增一頁 S-1a；② 只放 S2 下構與 P2 立面
    for b in plan.blocks:
        b.visible = False
        b.page = 0
    plan.page_count = 1
    pg = sl.add_sheet_page(plan)
    assert sl.page_code(pg) == 'S-1a'
    ctx = {'full_width_m': 9.0, 'span_length_m': 20.0}
    b_lo2 = layout_catalog.place_drawing(plan, cat['plan_lower_s2'], pg, context=ctx)
    b_p2 = layout_catalog.place_drawing(plan, cat['pier_p2'], pg, context=ctx)
    assert b_lo2.ref == 2 and b_p2.ref == 2 and b_lo2.id == 'plan_lower_s2'
    assert layout_catalog.item_placement(plan, cat['plan_lower_s2']) == pg
    assert layout_catalog.item_placement(plan, cat['plan_lower']) is None
    # ③ 自動排列 → ④ 確認
    assert layout_arrange.auto_arrange_page(plan, pg)
    assert sl.confirm_page(plan, pg) == [] and pg in plan.confirmed_pages
    assert 'S-1 尚未插入任何圖面' in sl.confirm_page(plan, 0)[0]
    b_p2.x += 1.0
    sl.unconfirm_page(plan, pg)
    assert pg not in plan.confirmed_pages
    # 保存／載入保留 ref 與已確認頁
    sl.confirm_page(plan, pg)
    re = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    assert layout_catalog.find_block(re, sl.BLOCK_PIER, 2).ref == 2 and re.confirmed_pages == [pg]
    # 刪除第 1 頁：S-1a 往前遞補為 S-1
    assert sl.remove_sheet_page(re, 0)
    assert re.page_count == 1 and layout_catalog.find_block(re, sl.BLOCK_PIER, 2).page == 0 and re.confirmed_pages == [0]

    folder = folders.ensure(tmp_path / '07.多跨橋')
    excel_vals = {
        'spans': '3', 'length': '60', 'distribution': '3@20M',
        'full_width': '9.0', 'width_min': '8.0',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '1.2', 'girder_width': '0.4',
        'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2', 'railing': '0.85',
    }
    res = cad_export.export_zwcad_package(
        workspace.load(folder), '多跨橋', excel_vals,
        export_dir=folder / folders.BASIC / 'cad_ms', layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert any('第2跨' in t for t in texts)
    assert any('P2橋墩立面圖' in t for t in texts)
    assert not any('第1跨' in t for t in texts) and not any('P1橋墩立面圖' in t for t in texts)
    assert any('P1帽梁投影' in t or 'P2帽梁投影' in t for t in texts)


def test_pci_anti_fall_hugs_bottom_flange_and_bearing_width():
    from bridgerepair.core import pier as pr
    from bridgerepair.core import section

    sec = section.compute_section_model({
        'girder_type': '預力I型梁', 'girder_material': '預力混凝土', 'full_width': '9.0', 'width_min': '8.0',
        'girder_count': '4', 'girder_height': '2.0', 'girder_width': '1.1', 'cantilever_width': '0.95',
        'inner_slab_width': '1.3', 'span_length': '35', 'girder_spacing': '2.4',
    })
    assert sec.kind == section.KIND_PCI and sec.pci_spec
    gbf = float(sec.pci_spec['GBF']) / 100.0
    pm = pr.compute_pier_model(sec, {'pier_type': '(單)柱式', 'has_anti_fall': True}, span_count=2, clearance_m=3.2)
    assert all(abs(b.width - gbf) < 1e-6 for b in pm.bearings)          # 支承＝下翼板寬
    inner = [b for b in pm.anti_fall_blocks if b.position == 'inner']
    assert inner
    gs = sorted(sec.flat_girders_cad(), key=lambda g: g['center_x_m'])
    expect = (gs[1]['center_x_m'] - gs[0]['center_x_m']) - gbf
    assert abs(inner[0].width - expect) < 1e-6                           # 緊貼下翼板
    assert abs(inner[0].x_left - (gs[0]['center_x_m'] + gbf / 2.0)) < 1e-6


def test_break_lines_and_abutment_cross_sections(tmp_path):
    """橋台／橋墩可編輯截斷線位置（水平＋垂直）；出圖可插入 A1、A2 橋台端橫斷面（含橋台）。"""
    import ezdxf
    from bridgerepair.core import abutment as ab
    from bridgerepair.core import cad_export, sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core import pier as pr
    from bridgerepair.core.section import KIND_T_GIRDER, SectionModel

    sec = SectionModel()
    sec.kind = KIND_T_GIRDER
    sec.girder_height = 1.0
    sec.deck_thickness = 0.2
    # 橋台：水平截斷線改到地面下 1.2m；垂直截斷線切掉背填土側
    a = ab.compute_abutment_model(sec, {'abut_type': '重力式', 'break_h_cm': 120, 'break_v_on': True,
                                        'break_v_cm': 140}, clearance_m=3.0)
    prof = a.profile()
    assert abs(min(y for _x, y in prof) + 1.2) < 1e-9 and abs(max(x for x, _y in prof) - 1.4) < 1e-9
    assert a.to_dict()['break_lines']['vertical_on'] is True
    cut = ab.compute_abutment_model(sec, {'break_v_on': True, 'break_v_cm': 50}, clearance_m=3.0)
    assert cut.break_v_x >= cut.seat_w + cut.backwall_w and cut.warnings       # 不可切到背牆
    above = ab.compute_abutment_model(sec, {'break_h_cm': -200}, clearance_m=3.0)
    assert above.break_y > 0 and above.break_y <= above.seat_y - above.ledge_h  # 地面以上截斷
    # 橋墩：預設不截斷；水平截斷位置留空＝墩高一半
    full = SectionModel()
    full.kind = KIND_T_GIRDER
    full.full_width = 9.0
    pm = pr.compute_pier_model(full, {'pier_height_m': 4.0, 'break_h_on': True, 'break_v_on': True,
                                      'break_v_m': 5.0}, span_count=2)
    assert pm.break_h_on and abs(pm.break_h_m - 2.0) < 1e-9 and abs(pm.break_v_m - 5.0) < 1e-9
    assert pm.to_cad_dict()['break_lines']['horizontal_on'] is True
    assert not pr.compute_pier_model(full, None, span_count=2).break_h_on

    # 出圖清單：S1 橫斷面（不含橋台）＋ A1／A2 橫斷面（含橋台）
    cat = {i.key: i for i in layout_catalog.drawing_catalog(1, [])}
    assert cat['section'].title == 'S1 橫斷面（不含橋台）'
    assert cat['section_abut_a1'].title.startswith('A1') and cat['section_abut_a2'].ref == 2
    plan = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=20.0, span_count=2, scale=100)
    pg = sl.add_sheet_page(plan)
    ctx = {'full_width_m': 9.0, 'span_length_m': 20.0, 'pier_height_m': 3.0}
    b1 = layout_catalog.place_drawing(plan, cat['section_abut_a1'], pg, context=ctx)
    b2 = layout_catalog.place_drawing(plan, cat['section_abut_a2'], pg, context=ctx)
    assert b1.ref == 1 and b2.ref == 2 and b1.height > plan.block_of(sl.BLOCK_SECTION).height

    folder = folders.ensure(tmp_path / '08.橋台斷面橋')
    abut_spec = ab.format_abutment_spec({'abut_type': '重力式', 'has_anti_fall': True, 'break_h_cm': 80})
    pier_spec = pr.format_pier_spec({'pier_type': '(單)柱式', 'has_anti_fall': True, 'break_h_on': True,
                                     'break_v_on': True, 'break_v_m': 4.5})
    excel_vals = {
        'spans': '2', 'length': '40', 'distribution': '2@20M', 'full_width': '9.0', 'width_min': '8.0',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '4', 'girder_height': '1.2',
        'girder_width': '0.4', 'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2',
        'railing': '0.85', 'height_now': '3.0', 'abutment_data': abut_spec, 'pier_data': pier_spec,
    }
    res = cad_export.export_zwcad_package(workspace.load(folder), '橋台斷面橋', excel_vals,
                                          export_dir=folder / folders.BASIC / 'cad_a', layout_plan=plan)
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert any('A1橋台立面圖（' in t for t in texts) and any('A2橋台立面圖（' in t for t in texts)
    assert any(t.startswith('%%US1 橫斷面圖') for t in texts)


def test_widened_shared_abutment_and_tapered_cantilever_diaphragms():
    """v2.6.001：擴建分段共用橋台、T 梁懸臂隔梁梯形（端部寬）、橋台寬不超過全寬。"""
    import ezdxf
    from bridgerepair.core import abutment as ab, cad_export, diaphragm, section
    from bridgerepair.core import widened_spec

    spec_w = widened_spec.build_default_widened_spec(
        [3, 2], 11.9,
        {'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'full_width': '11.9', 'deck': '0.25',
         'girder_height': '1.0', 'girder_width': '0.3'},
    )
    spec_w['segments'][0].update(width=7.8, left_cantilever=1.0, right_cantilever=0.5)
    spec_w['segments'][1].update(width=4.05, left_cantilever=0.45, right_cantilever=0.60)
    sec = section.compute_section_model({
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'section_group': '3+2', 'widened_section': widened_spec.format_widened_spec(spec_w),
        'distribution': '2@15M', 'spans': '2',
    })
    dsp = diaphragm.default_diaphragm_spec(sec, 15.0)
    assert dsp['cant_tip_m'] == 0.10
    dsp['height_m'] = 0.5
    dsp['cant_tip_m'] = 0.1
    # 端部寬經正規化保留（含 0＝三角形）
    assert diaphragm.resolve_diaphragm_spec(sec, dict(dsp, cant_tip_m=0), 15.0)['cant_tip_m'] == 0.0
    pm = diaphragm.compute_deck_plan_model(sec, dsp, span_index=1, span_count=2, span_lengths=[15.0, 15.0])
    cants = diaphragm.end_cantilever_diaphragms(pm, at_start=True)
    by_bay = {d.bay_id: d for d in cants}
    assert set(by_bay) == {'L', 's1R', 's2L', 'R'}
    assert by_bay['L'].tip_at_left and by_bay['s2L'].tip_at_left
    assert not by_bay['R'].tip_at_left and not by_bay['s1R'].tip_at_left
    assert all(abs(d.tip_m - 0.1) < 1e-9 for d in cants)
    assert pm.to_cad_dict()['cant_tip_m'] == 0.1
    # 平面圖：橋台背牆帶與橋座虛線帶不超出全寬（DXF）
    abut_p = ab.compute_abutment_model(sec, {'abut_type': '重力式'}, clearance_m=3.0)
    pm_p = diaphragm.compute_deck_plan_model(sec, dsp, span_index=1, span_count=1, span_lengths=[15.0],
                                             **ab.plan_support_kwargs(abut_p))
    doc_p = ezdxf.new()
    msp_p = doc_p.modelspace()
    cad_export._draw_deck_plan(msp_p, pm_p, 0.0, 0.0, [], scale=100, k=1.0)
    band_xs = [x for e in msp_p.query('LWPOLYLINE') if e.dxf.layer == '4'
               for x, _y in e.get_points('xy')]
    assert band_xs and min(band_xs) >= -1e-6 and max(band_xs) <= 11.9 + 1e-6
    # v2.12：左側內層將背牆＋B2 合併為單一尺寸段，外層為跨長
    dims = {e.dxf.text: e.dxf.insert.x for e in msp_p.query('TEXT') if e.dxf.layer == 'DIM'}
    merged_cm = str(int(round((abut_p.backwall_w + abut_p.seat_w) * 100)))
    assert merged_cm in dims and '1500' in dims
    assert dims['1500'] < dims[merged_cm] < 0.0
    trap = diaphragm.cantilever_diaphragm_profile(1.0, 0.0, 0.5, 0.1)
    assert trap == [(1.0, 0.0), (0.0, 0.0), (0.0, 0.1), (1.0, 0.5)]

    # DXF：A1 橫斷面（擴建分段共用橋台）橋台寬＝全寬，懸臂隔梁為梯形 4 點封閉線
    abut = ab.compute_abutment_model(sec, {'abut_type': '重力式'}, clearance_m=3.0)
    doc = ezdxf.new()
    msp = doc.modelspace()
    cad_export._draw_cross_section(msp, sec, 0.0, 0.0, [], scale=100, k=1.0, abut=abut, abut_label='A1',
                                   diaphragm_h=0.5, cant_diaphs=cants)
    xs = [x for e in msp.query('LWPOLYLINE') if e.dxf.layer in ('4', '5', '2') for x, _y in e.get_points('xy')]
    assert min(xs) >= -1e-6 and max(xs) <= 11.9 + 1e-6
    traps = [e for e in msp.query('LWPOLYLINE') if e.dxf.layer == '3' and len(e) == 4 and e.closed
             and abs(sorted(p[1] for p in e.get_points('xy'))[1] - (1.0 + 0.25 - 0.5)) > 1e-6]
    assert len(traps) >= 4



def test_abutment_anti_fall_height_editable():
    """v2.6.005：橋台防落高可另外指定（留空＝沿用橋墩）；橋墩未設防落時橋台仍可畫防落。"""
    import ezdxf
    from bridgerepair.core import abutment as ab, cad_export, pier as pr, section
    sec = section.compute_section_model({
        'full_width': '9.0', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '4',
        'girder_height': '1.5', 'girder_width': '0.4', 'cantilever_width': '0.7', 'inner_slab_width': '2.0',
        'deck': '0.2', 'spans': '2', 'distribution': '2@15M'})
    a0 = ab.compute_abutment_model(sec, {'has_anti_fall': True}, clearance_m=3.0)
    assert a0.af_height == 0.0 and a0.to_dict()['af_height_m'] == 0.0
    a1 = ab.compute_abutment_model(sec, {'has_anti_fall': True, 'af_height_cm': 55}, clearance_m=3.0)
    assert a1.af_height == 0.55
    pm = pr.compute_pier_model(sec, {'has_anti_fall': True}, clearance_m=3.0, span_count=2)
    assert all(b.height == 0.55 for b in ab.abutment_anti_fall(sec, a1, None)[0])
    assert [b.height for b in ab.abutment_anti_fall(sec, a0, None)[0]] == \
        [b.height for b in pm.anti_fall_blocks]

    # DXF：橋墩未勾防落，橋台勾防落＋指定 55cm → A1 橫斷面仍畫出 55cm 防落
    from bridgerepair.core import sheet_layout as sl
    from bridgerepair.core import layout_catalog
    plan = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=15.0, span_count=2, scale=100)
    for b in plan.blocks:
        b.visible = False
    plan.page_count = 1
    cat = {i.key: i for i in layout_catalog.drawing_catalog(2, [])}
    layout_catalog.place_drawing(plan, cat['section_abut_a1'], 0, context={'full_width_m': 9.0, 'span_length_m': 15.0})
    import tempfile
    from pathlib import Path
    from bridgerepair.core import folders, workspace
    tmp = Path(tempfile.mkdtemp())
    folder = folders.ensure(tmp / '01.測試橋')
    ev = {'spans': '2', 'length': '30', 'distribution': '2@15M', 'full_width': '9.0', 'girder_type': 'T型梁',
          'girder_material': '鋼筋混凝土', 'girder_count': '4', 'girder_height': '1.5', 'girder_width': '0.4',
          'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2', 'height_now': '3.0',
          'abutment_data': ab.format_abutment_spec({'has_anti_fall': True, 'af_height_cm': 55}),
          'pier_data': pr.format_pier_spec({'has_anti_fall': False})}
    res = cad_export.export_zwcad_package(workspace.load(folder), '測試橋', ev, export_dir=tmp / 'cad', layout_plan=plan)
    msp = ezdxf.readfile(str(res.dxf_path)).modelspace()
    heights = set()
    for e in msp.query('LWPOLYLINE'):
        if e.dxf.layer != '3' or len(e) not in (4, 5):
            continue
        ys = sorted(p[1] for p in e.get_points('xy'))
        heights.add(round(float(ys[-1] - ys[0]), 3))
    # 端橫隔梁 1.2m：防落上限＝1.5＋0.15－1.2＝0.45m（指定 55cm 超過上限，以 45cm 繪製）
    assert 0.45 in heights


def test_repair_folder_photos_and_export(tmp_path):
    """v2.6.006：維修資料夾 — 位置圖／入圖照片優先讀取維修資料夾，ZWCAD 匯出改放 {維修資料夾}\\cad_export。"""
    import os
    import ezdxf
    from PySide6.QtGui import QColor, QImage
    from bridgerepair.core import cad_export, folders, workspace

    work = folders.ensure(tmp_path / 'work' / '01.測試橋')
    repair = tmp_path / '06.維修設計案' / '橋梁資料' / '測試橋'

    def img(p, c='#778899'):
        p.parent.mkdir(parents=True, exist_ok=True)
        im = QImage(400, 300, QImage.Format.Format_RGB32)
        im.fill(QColor(c))
        im.save(str(p))
        return p

    w_loc = img(work / folders.LOCATION / workspace.LOCATION_FILE)
    img(work / folders.OTHER / '工作_照片.jpg')
    d = workspace.load(work)
    assert d.repair_folder is None and d.location_image == w_loc
    assert d.cad_export_dir() == work / folders.BASIC / 'cad_export'

    # 設定維修資料夾（尚未複製 04／05）→ 仍沿用工作資料夾，但匯出改到維修資料夾
    repair.mkdir(parents=True)
    workspace.set_repair_folder(work, str(repair))
    d = workspace.load(work)
    assert d.repair_folder == repair and d.location_image == w_loc
    assert d.other_photos == work / folders.OTHER
    assert d.cad_export_dir() == repair / 'cad_export'

    # 複製 04.location／05.otherPic 到維修資料夾 → 優先讀取維修資料夾
    r_loc = img(repair / folders.LOCATION / workspace.LOCATION_FILE)
    os.utime(w_loc, (1, 1))
    img(repair / folders.OTHER / '維修_照片A.jpg')
    img(repair / folders.OTHER / '維修_照片B.jpg')
    d = workspace.load(work)
    assert d.location_image == r_loc
    assert d.other_photos == repair / folders.OTHER
    names = [p['filename'] for p in workspace.collect_other_photos(d)]
    assert names == ['維修_照片A.jpg', '維修_照片B.jpg']
    assert all(p['relative_path'].startswith(folders.OTHER) for p in workspace.collect_other_photos(d))
    # 工作資料夾重新截取 GIS（較新）→ 改用工作資料夾的位置圖
    os.utime(r_loc, (1, 1))
    os.utime(w_loc, None)
    assert workspace.load(work).location_image == w_loc

    # 匯出：DXF 與圖片副本都在維修資料夾 cad_export，IMAGE 連結指向該處
    d = workspace.load(work)
    ev = {'spans': '1', 'length': '15', 'full_width': '8.0', 'girder_type': 'T型梁', 'girder_count': '3',
          'girder_height': '1.0', 'deck': '0.2'}
    res = cad_export.export_zwcad_package(d, '測試橋', ev, export_dir=d.cad_export_dir())
    assert res.dxf_path.parent == repair / 'cad_export'
    doc = ezdxf.readfile(str(res.dxf_path))
    files = [res.dxf_path.parent / idef.dxf.filename.replace('\\', '/') for idef in doc.objects.query('IMAGEDEF')]
    assert files and all(repair / 'cad_export' / 'images' == f.parent for f in files)
    assert all(f.is_file() for f in files)

    # 取消維修資料夾 → 回到工作資料夾
    workspace.set_repair_folder(work, '')
    d = workspace.load(work)
    assert d.repair_folder is None and d.other_photos == work / folders.OTHER


def test_v27_rail_u_filter_photo_caption_wrap_dims_and_output_groups(tmp_path):
    """v2.7.000：金屬護欄損傷（m）、U≥2 過濾、照片標題帶入、90° 轉折面積、尺寸線位置、輸出分組重複出圖。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import DefectAnnotation, dimension_chains, REPAIR_TYPE_RAIL, REPAIR_TYPES, VIEW_PLAN
    from bridgerepair.core.repair_targets import classify_repair_type, extract_rebar_targets, parse_photo_caption
    from bridgerepair.core.annotation_wraps import side_wrap_strips

    # 1. 金屬護欄損傷：單位 m
    assert REPAIR_TYPE_RAIL in REPAIR_TYPES
    rail = DefectAnnotation(id='r', view=VIEW_PLAN, span_index=1, x=0, y=1, width=0.1, height=3.0,
                            repair_type=REPAIR_TYPE_RAIL)
    assert rail.unit == 'm' and rail.quantity == 3.0
    assert classify_repair_type('護欄', '金屬護欄變形') == REPAIR_TYPE_RAIL

    # 2. 劣化帶入：BMS 掃描格式（rows 帶 keys）全部讀取；min_u=2 剔除 U=1
    def item(det, u, repaired=False):
        return {'status': '缺失', 'deru': f'D2E3R0U{u}', 'deterioration': det, 'repaired': repaired,
                'fields': {'deterioration': det, 'u': str(u), 'remark': ''}}
    scan = {'rows': [
        {'keys': {'component_form': 'A', 'component_id': '1'}, 'component': '主梁', 'label': '1G1',
         'defects': [item('混凝土剝落鋼筋外露', 3), item('裂縫', 1)]},
        {'keys': {'component_form': 'B', 'component_id': '2'}, 'component': '橋面板', 'label': 'S1',
         'defects': [item('白華', 2), item('混凝土剝落', 4, repaired=True)]},
    ]}
    all_t = extract_rebar_targets(scan)
    assert len(all_t) == 3
    u2 = extract_rebar_targets(scan, min_u=2)
    assert len(u2) == 2 and all(t['u'] >= 2 for t in u2)

    # 6. 照片標題 → 劣化位置
    cap = parse_photo_caption('No.3 1G1-主梁混凝土剝落鋼筋外露')
    assert cap == {'target_no': 'No.3', 'location': '1G1-主梁', 'deterioration': '混凝土剝落鋼筋外露'}

    # 5. 90° 轉折：平面寬＋轉折寬；左側視圖畫在橋面板側面（懸臂板 z＝梁高）
    a = DefectAnnotation(id='w', view=VIEW_PLAN, span_index=1, x=0.0, y=2.0, width=0.5, height=10.0,
                         target_no='No.1', wrap_left_m=0.25, output_group='橋面板')
    assert abs(a.area_m2 - 7.5) < 1e-9
    assert cad_export.group_quantity_formula([a], single_fixed=True) == 'A=(0.50m+0.25m)*10.00m=7.50m²'
    strips = side_wrap_strips([a], 'left', 1, full_width_m=8, girder_height_m=0.9, cantilever_m=0.8)
    assert len(strips) == 1 and strips[0][1:] == (2.0, 0.9, 10.0, 0.25)
    assert side_wrap_strips([a], 'right', 1, full_width_m=8, girder_height_m=0.9, cantilever_m=0.8) == []

    # 8. 尺寸線位置可替換（上方／右側）
    b = DefectAnnotation(id='b', view=VIEW_PLAN, span_index=1, x=3.0, y=4.0, width=0.5, height=0.5,
                         dim_h_pos='above', dim_v_pos='right')
    ch = dimension_chains([a, b], 8.0)
    assert any(above for _y, above, _xs in ch['h']) and any(not above for _y, above, _xs in ch['h'])
    assert any(right for _x, right, _ys in ch['v'])

    # 3. 輸出分組 → 圖面清單出現「橋面板修復平面示意圖」，DXF 中分組圖面只畫該組缺失
    groups = layout_catalog.output_groups_of([a, b])
    assert groups == [(sheet_layout.BLOCK_PLAN_LOWER, 1, '橋面板')]
    cat = layout_catalog.drawing_catalog(1, groups=groups)
    gitem = next(it for it in cat if it.out_group == '橋面板')
    assert gitem.title == '下構平面（橋面板）' and sum(1 for it in cat if it.out_group == '橋面板') == 1
    plan = layout_catalog.build_default_layout(full_width_m=8, span_length_m=12)
    layout_catalog.place_drawing(plan, gitem, 0)
    blk = layout_catalog.find_block(plan, sheet_layout.BLOCK_PLAN_LOWER, 1, '橋面板')
    assert blk is not None and blk.group == '橋面板'
    assert layout_catalog.find_block(plan, sheet_layout.BLOCK_PLAN_LOWER, 1).group == ''

    folder = folders.ensure(tmp_path / '07.分組橋')
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '12', 'full_width': '8', 'girder_type': 'T型梁', 'girder_count': '3',
        'girder_height': '0.9', 'girder_width': '0.35', 'cantilever_width': '0.8', 'inner_slab_width': '2.5',
        'deck': '0.2', 'railing': '0.9',
    }
    res = cad_export.export_zwcad_package(data, '分組橋', excel_vals, export_dir=tmp_path / 'out', scale=100,
                                          annotations=[a, b], include_photos=False, include_location=False,
                                          layout_plan=plan)
    msp = ezdxf.readfile(str(res.dxf_path)).modelspace()
    texts = [e.plain_text() if e.dxftype() == 'MTEXT' else e.dxf.text
             for e in msp if e.dxftype() in ('MTEXT', 'TEXT')]
    assert any('橋面板修復平面示意圖' in t for t in texts)
    assert sum(1 for t in texts if t.startswith('No.1')) == 1


def test_v28_mirror_leader_merge_and_side_wrap_fixes(tmp_path):
    """v2.8.000：fmt_num 整數去零修正、右側視圖 X 鏡像、CAD 鏡像操作、相同劣化引線合併與解除。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import (
        callout_group_key, DefectAnnotation, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, VIEW_PLAN, VIEW_SECTION,
    )
    from bridgerepair.core.annotation_merge import (
        auto_merge_same_defects, merge_annotations_leader, mirror_annotation, unmerge_annotations_leader,
    )
    from bridgerepair.core.annotation_wraps import side_wrap_strips
    from bridgerepair.core.girder_specs import fmt_num

    # 1. fmt_num(20.0, 0) 不可把整數尾端的 0 截成 '2'
    assert fmt_num(20.0, 0) == '20'
    assert fmt_num(100.0, 0) == '100'
    assert fmt_num(1.50, 2) == '1.5'
    assert fmt_num(0.0, 0) == '0'

    # 2. CAD 鏡像：左右鏡像對調 X、wrap_left↔wrap_right、dim_v_pos、維修位置 S1-L→S1-R
    a_left = DefectAnnotation(
        id='ann_001', view=VIEW_PLAN, span_index=1, x=0.0, y=0.70, width=0.30, height=5.00,
        target_no='No.1', location_text='S1-L', wrap_left_m=0.20, dim_v_pos='left',
    )
    a_right = mirror_annotation(
        a_left, axis='vertical', axis_pos=10.10 / 2.0,
        ref_width_m=10.10, ref_height_m=6.30, new_id='ann_002',
    )
    assert abs(a_right.x - 9.80) < 1e-6 and abs(a_right.y - 0.70) < 1e-6
    assert a_right.wrap_left_m == 0.0 and abs(a_right.wrap_right_m - 0.20) < 1e-6
    assert a_right.location_text == 'S1-R' and a_right.dim_v_pos == 'right'
    assert a_right.target_no == 'No.1'

    # 上下鏡像對調 Y、A1↔A2、dim_h_pos
    a_top = mirror_annotation(
        DefectAnnotation(id='ann_003', view=VIEW_PLAN, span_index=1, x=1.0, y=0.5, width=0.6, height=0.6,
                         target_no='No.2', location_text='A1橋台-上游', dim_h_pos='below'),
        axis='horizontal', axis_pos=6.30 / 2.0, ref_width_m=10.10, ref_height_m=6.30, new_id='ann_004',
    )
    assert abs(a_top.y - 5.20) < 1e-6 and a_top.location_text == 'A2橋台-上游' and a_top.dim_h_pos == 'above'

    # 立面左右鏡像對調 side L↔R
    sec_l = DefectAnnotation(id='ann_005', view=VIEW_SECTION, x=0.5, y=0.3, width=0.8, height=0.4, side='L')
    sec_r = mirror_annotation(sec_l, axis='vertical', axis_pos=5.0, ref_width_m=10.0, ref_height_m=3.0, new_id='ann_006')
    assert abs(sec_r.x - 8.7) < 1e-6 and sec_r.side == 'R'

    # 3. 側視圖 90° 轉折：左側 x＝y；右側由終點往起點看，x＝span_length_m - (y + height)
    left_strips = side_wrap_strips([a_left, a_right], 'left', 1, full_width_m=10.10, girder_height_m=0.0, span_length_m=6.30)
    right_strips = side_wrap_strips([a_left, a_right], 'right', 1, full_width_m=10.10, girder_height_m=0.0, span_length_m=6.30)
    assert len(left_strips) == 1 and left_strips[0][0].id == 'ann_001' and abs(left_strips[0][1] - 0.70) < 1e-6
    assert len(right_strips) == 1 and right_strips[0][0].id == 'ann_002' and abs(right_strips[0][1] - 0.60) < 1e-6

    # 4. 相同劣化引線合併（保留原編號 No.1、No.2 與統一編號兩種模式）與解除合併
    d1 = DefectAnnotation(id='a1', view=VIEW_PLAN, span_index=1, x=0.2, y=1.0, width=0.5, height=1.0,
                          target_no='No.1', location_text='1G1', repair_type=REPAIR_TYPE_REBAR)
    d2 = DefectAnnotation(id='a2', view=VIEW_PLAN, span_index=1, x=5.0, y=1.0, width=0.5, height=1.0,
                          target_no='No.2', location_text='1G3', repair_type=REPAIR_TYPE_REBAR)
    d3 = DefectAnnotation(id='a3', view=VIEW_PLAN, span_index=1, x=0.2, y=0.1, width=0.6, height=0.6,
                          target_no='No.3', location_text='A1橋台', repair_type=REPAIR_TYPE_VEG)
    items = [d1, d2, d3]
    gcnt, aff = auto_merge_same_defects(items, view=VIEW_PLAN, span_index=1, unify_no=False)
    assert (gcnt, aff) == (1, 2)
    assert callout_group_key(d1) == callout_group_key(d2) and callout_group_key(d3) != callout_group_key(d1)
    callout_txt = cad_export.format_group_callout([d1, d2], 8.0)
    assert callout_txt.startswith('No.1、No.2\n')
    assert '維修位置:1G1、1G3' in callout_txt and '=1.00m²' in callout_txt

    # 解除合併後各自獨立
    assert unmerge_annotations_leader(items, ['a2']) == 1
    assert callout_group_key(d1) != callout_group_key(d2)

    # 手動合併（統一編號）並驗證 DXF 僅輸出一則合併引線文字
    assert merge_annotations_leader(items, ['a1', 'a2'], unify_no=True) == 2
    assert d1.target_no == 'No.1' and d2.target_no == 'No.1'

    # 序列化保留 leader_group
    merge_annotations_leader(items, ['a1', 'a2'], unify_no=False)
    rt = DefectAnnotation.from_dict(d1.to_cad_dict(8.0))
    assert rt.leader_group == d1.leader_group and rt.leader_group != ''

    # DXF 匯出：同 leader_group 的不同編號（No.1、No.2）合成一則 MTEXT
    d2.target_no = 'No.2'
    folder = folders.ensure(tmp_path / '08.合併引線橋')
    data = workspace.load(folder)
    excel_vals = {'spans': '1', 'length': '6.3', 'full_width': '10.1', 'girder_type': '實心板梁', 'deck': '0.45', 'railing': '0.85'}
    plan = layout_catalog.build_default_layout(full_width_m=10.1, span_length_m=6.3)
    res = cad_export.export_zwcad_package(data, '合併引線橋', excel_vals, export_dir=tmp_path / 'out2', scale=100,
                                          annotations=[d1, d2, d3], include_photos=False, include_location=False,
                                          layout_plan=plan)
    msp = ezdxf.readfile(str(res.dxf_path)).modelspace()
    mtexts = [e.plain_text() for e in msp if e.dxftype() == 'MTEXT']
    assert any('No.1、No.2' in t and '1G1、1G3' in t for t in mtexts)


def test_v28_out_of_bounds_extension_lines_and_flow_direction(tmp_path):
    """v2.8.000：橋梁本體外側標註（負座標／超出邊界）、自動與手動延伸線段、水流方向（上下游側）存檔與 DXF 匯出。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.flow import FLOW_L2R, FLOW_R2L, side_flow_tag
    from bridgerepair.core.annotations import (
        boundary_extension_lines, DefectAnnotation, dimension_chains, ExtensionLine, load_annotations_extras,
        REPAIR_TYPE_VEG, save_annotations, VIEW_PLAN,
    )
    from bridgerepair.core.annotation_merge import mirror_annotation

    # 1. 木本植生放在 (0, 0) 左下外側 (-0.30, -0.30) 與右側超出邊界：自動產生邊界延伸線與正確連續尺寸
    veg_bl = DefectAnnotation(
        id='ann_v1', view=VIEW_PLAN, span_index=1, x=-0.30, y=-0.30, width=0.60, height=0.60,
        target_no='No.1', location_text='A1橋台-上游側翼牆', repair_type=REPAIR_TYPE_VEG,
    )
    veg_tr = DefectAnnotation(
        id='ann_v2', view=VIEW_PLAN, span_index=1, x=10.20, y=6.10, width=0.60, height=0.60,
        target_no='No.2', location_text='A2橋台-下游側翼牆', repair_type=REPAIR_TYPE_VEG,
    )
    auto_segs = boundary_extension_lines([veg_bl, veg_tr], ref_width_m=10.10, ref_height_m=6.30)
    # 左下同時超出 x<0 與 y<0；右上同時超出 x>W 與 y>H
    assert any(x1 < 0.0 and y1 == 0.0 and x2 == 0.0 for x1, y1, x2, y2 in auto_segs)
    assert any(x1 == 0.0 and y1 < 0.0 and y2 == 0.0 for x1, y1, x2, y2 in auto_segs)
    assert any(x2 > 10.10 and y1 == 6.30 for x1, y1, x2, y2 in auto_segs)
    assert any(x1 == 10.10 and y2 > 6.30 for x1, y1, x2, y2 in auto_segs)

    chains = dimension_chains([veg_bl], ref_width_m=10.10, ref_height_m=6.30)
    assert chains['h'] and chains['h'][0][2] == [-0.30, 0.0, 0.30]
    assert chains['v'] and chains['v'][0][2] == [-0.30, 0.0, 0.30]

    # 2. 左右鏡像同時支援外側座標，並自動對調「上游↔下游」
    mir = mirror_annotation(
        veg_bl, axis='vertical', axis_pos=10.10 / 2.0,
        ref_width_m=10.10, ref_height_m=6.30, new_id='ann_v3',
    )
    assert abs(mir.x - 9.80) < 1e-6 and abs(mir.y - (-0.30)) < 1e-6
    assert '下游側' in mir.location_text

    # 3. 水流方向與左右側視圖「上游側／下游側」對應
    assert side_flow_tag(FLOW_L2R, 'left') == '上游側' and side_flow_tag(FLOW_L2R, 'right') == '下游側'
    assert side_flow_tag(FLOW_R2L, 'left') == '下游側' and side_flow_tag(FLOW_R2L, 'right') == '上游側'

    # 4. 儲存與還原 annotations.json（含 flow_direction 與 extension_lines）
    folder = folders.ensure(tmp_path / '09.水流延伸橋')
    ext = ExtensionLine(id='ext_001', view=VIEW_PLAN, span_index=1, x1=-1.50, y1=0.0, x2=0.0, y2=0.0, label='翼牆線')
    save_annotations(folder, [veg_bl], ref_width_m=10.10, flow_direction=FLOW_L2R, extension_lines=[ext])
    extras = load_annotations_extras(folder)
    assert extras['flow_direction'] == FLOW_L2R
    assert len(extras['extension_lines']) == 1 and extras['extension_lines'][0].label == '翼牆線'

    data = workspace.load(folder)
    assert data.flow_direction == FLOW_L2R and len(data.extension_lines) == 1

    # 5. DXF 匯出驗證：圖層 '4' 含延伸線段與水流方向文字，側視圖標題帶（上游側）
    excel_vals = {
        'spans': '2', 'length': '20', 'full_width': '10.1',
        'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
    }
    plan = layout_catalog.build_default_layout(full_width_m=10.1, span_length_m=10.0, span_count=2)
    sl_blk = plan.block_of(sheet_layout.BLOCK_SIDE_LEFT)
    if sl_blk is not None:
        sl_blk.visible = True
    res = cad_export.export_zwcad_package(
        data, '水流延伸橋', excel_vals, export_dir=tmp_path / 'out_flow', scale=100,
        include_photos=False, include_location=False, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    texts = [e.dxf.text for e in msp if e.dxftype() == 'TEXT']
    assert '水流方向' in texts
    assert '翼牆線' in texts
    assert any('左側視圖（上游側）' in t for t in texts)
    dashed_l4 = [e for e in msp if e.dxftype() == 'LINE' and e.dxf.layer == '4' and e.dxf.linetype == 'DASHED']
    assert len(dashed_l4) >= 3


def test_v29_presets_cad_fixes_rotation_and_girder_side_pairs(tmp_path):
    """v2.9：橋面清理與預設工項調整、指北針最上層／標題清除／位置圖參考地標／90°水平引線／主梁左右側成對出圖。"""
    import ezdxf
    from bridgerepair.core import cad_export, folders, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import (
        DEFAULT_LOCATIONS, DEFAULT_METHOD_OPTIONS, DEFAULT_TEXTS, DefectAnnotation, REPAIR_TYPE_CLEAN, REPAIR_TYPE_CRACK,
        REPAIR_TYPE_OTHER, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, save_annotations, summary_text, UNIT_BRIDGE, VIEW_PLAN_UPPER,
        VIEW_SIDE_LEFT,
    )
    from bridgerepair.core.repair_targets import classify_repair_type

    # 1. 新增工項「橋面清理」與預設工項調整
    assert DEFAULT_LOCATIONS[REPAIR_TYPE_CLEAN] == '橋梁路面'
    assert DEFAULT_TEXTS[REPAIR_TYPE_CLEAN] == ('橋面與伸縮縫積土、兩側排水孔阻塞', '橋面、橋台、護欄洩水孔泥沙及伸縮縫清理')
    assert DEFAULT_TEXTS[REPAIR_TYPE_VEG] == ('木本植物生長', '橋面、橋台、橋面板、護欄附生植物清理')
    assert 'ST-9a' in DEFAULT_TEXTS[REPAIR_TYPE_REBAR][1]
    assert len(DEFAULT_METHOD_OPTIONS[REPAIR_TYPE_REBAR]) == 2
    assert DEFAULT_TEXTS[REPAIR_TYPE_CRACK][1] == '裂縫寬度大於0.3mm修補'
    assert DEFAULT_TEXTS[REPAIR_TYPE_OTHER][0] == '橋護欄高度不足'
    assert len(DEFAULT_METHOD_OPTIONS[REPAIR_TYPE_OTHER]) == 6
    assert classify_repair_type('橋面', '橋面與伸縮縫積土') == REPAIR_TYPE_CLEAN

    ann_clean = DefectAnnotation(id='c1', view=VIEW_PLAN_UPPER, span_index=1, x=1.0, y=2.0, width=1.6, height=1.0,
                                 target_no='No.1', location_text='橋梁路面', repair_type=REPAIR_TYPE_CLEAN)
    assert ann_clean.unit == UNIT_BRIDGE and ann_clean.quantity == 1.0 and ann_clean.quantity_text() == '1座'
    assert '橋面清理 1 座' in summary_text([ann_clean])
    assert cad_export.group_quantity_formula([ann_clean]) == '數量:1座'

    # 2. 主梁側視分組自動成對列出左＋右側視圖，支援出圖時同時勾選
    ann_g2 = DefectAnnotation(id='g2_l', view=VIEW_SIDE_LEFT, span_index=1, x=2.0, y=0.2, width=1.0, height=0.4,
                              target_no='No.2', output_group='1G2', component_code='1G2')
    og = layout_catalog.output_groups_of([ann_g2])
    assert (sheet_layout.BLOCK_SIDE_LEFT, 1, '1G2') in og
    assert (sheet_layout.BLOCK_SIDE_RIGHT, 1, '1G2') in og

    # 3. DXF 與 .scr 驗證：指北針圖層 BMS-指北針 + DRAWORDER + 標題欄清除 + 位置圖參考地標 + 90° 旋轉後水平引線
    folder = folders.ensure(tmp_path / '02.修正驗證橋')
    save_annotations(folder, [ann_clean, ann_g2], ref_width_m=8.0)
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '15', 'full_width': '8.0',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
        'lat': '23.7099', 'lon': '120.3576', 'landmark': '虎尾鎮北馬光聚落旁',
    }
    plan = layout_catalog.build_default_layout(full_width_m=8.0, span_length_m=15.0, span_count=1)
    up_blk = plan.block_of(sheet_layout.BLOCK_PLAN_UPPER)
    assert up_blk is not None
    up_blk.rotate_90()
    res = cad_export.export_zwcad_package(
        data, '修正驗證橋', excel_vals, export_dir=tmp_path / 'out_v29', scale=100,
        include_photos=False, include_location=True, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    texts = [e.dxf.text for e in msp if e.dxftype() == 'TEXT']
    assert '%%U橋梁位置圖' in texts and 'N.T.S.' in texts
    assert any('橋梁經緯度：' in t for t in texts)
    assert any('參考地標：虎尾鎮北馬光聚落旁' in t for t in texts)
    assert any(e.dxf.layer == cad_export.NORTH_LAYER for e in msp)
    # 旋轉 90° 的上構平面圖：橋面清理雙引線文字繪於圖塊內（不畫面積框），圖名在模型空間（0° 水平）
    assert any('橋面平面圖(上構：路面＋護欄)' in t for t in texts)
    scr_txt = res.template_scr_path.read_bytes().decode('cp950')
    assert 'DRAWORDER' in scr_txt and cad_export.NORTH_LAYER in scr_txt
    assert 'TEXT,MTEXT' in scr_txt
    assert 'DWGPREFIX' in scr_txt and 'bms_rel' in scr_txt


def test_v210_clean_leader_bend_sync_and_custom_block_scale(tmp_path):
    """v2.10：其他損傷可選單位(預設m)、彎折高度同步修復示意圖、個別圖說縮放與長橋非等比 N.T.S.。"""
    import ezdxf
    from bridgerepair.core import cad_export, folders, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import (
        REPAIR_TYPE_OTHER, REPAIR_TYPE_REBAR, UNIT_M, UNIT_M2, VIEW_PLAN,
        DefectAnnotation, save_annotations, sync_detail_wrap_heights_cm,
    )

    # 1. 其他損傷預設 m（護欄高度不足），且可手動切換為 m2
    a_rail = DefectAnnotation(id='o1', view=VIEW_PLAN, width=0.2, height=10.6, repair_type=REPAIR_TYPE_OTHER)
    assert a_rail.unit == UNIT_M and abs(a_rail.quantity - 10.6) < 1e-6
    assert cad_export.group_quantity_formula([a_rail]) == 'L=10.60m'
    a_m2 = DefectAnnotation(id='o2', view=VIEW_PLAN, width=1.0, height=2.0, repair_type=REPAIR_TYPE_OTHER, unit=UNIT_M2)
    assert a_m2.unit == UNIT_M2 and abs(a_m2.quantity - 2.0) < 1e-6

    # 2. 90° 彎折高度同步至主梁 H / 橋面板 h
    a_g = DefectAnnotation(id='g1', view=VIEW_PLAN, component_code='1G1', wrap_left_m=0.35, repair_type=REPAIR_TYPE_REBAR)
    a_s = DefectAnnotation(id='s1', view=VIEW_PLAN, component_code='1S1-1', wrap_right_m=0.20, repair_type=REPAIR_TYPE_REBAR)
    assert sync_detail_wrap_heights_cm([a_g, a_s], 25, 15) == (35, 20)

    # 3. 單一圖說個別縮放（custom_scale）與長橋非等比（scale_x != scale_y → N.T.S.）
    folder = folders.ensure(tmp_path / '03.長橋自訂比例')
    save_annotations(folder, [a_g, a_s], ref_width_m=8.0)
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '40', 'full_width': '8.0',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_height': '1.0', 'deck': '0.25', 'railing': '0.85',
    }
    plan = layout_catalog.build_default_layout(full_width_m=8.0, span_length_m=40.0, span_count=1)
    up = plan.block_of(sheet_layout.BLOCK_PLAN_UPPER)
    sec_b = plan.block_of(sheet_layout.BLOCK_SECTION)
    assert up is not None and sec_b is not None
    up.scale_x, up.scale_y = 2.0, 0.5
    sec_b.custom_scale = 1.5
    # to_dict / from_dict 保留個別比例
    plan2 = sheet_layout.SheetLayoutPlan.from_dict(plan.to_dict())
    assert abs(plan2.block_of(sheet_layout.BLOCK_PLAN_UPPER).scale_x - 2.0) < 1e-4
    assert abs(plan2.block_of(sheet_layout.BLOCK_SECTION).custom_scale - 1.5) < 1e-4

    res = cad_export.export_zwcad_package(
        data, '長橋自訂比例', excel_vals, export_dir=tmp_path / 'out_v210', scale=100,
        include_photos=False, include_location=False, layout_plan=plan2,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    texts = [e.dxf.text for e in msp if e.dxftype() == 'TEXT']
    assert any('橋面平面圖(上構：路面＋護欄)' in t for t in texts) and 'N.T.S.' in texts
    inserts = [e for e in msp if e.dxftype() == 'INSERT']
    assert any(ins.dxf.name.endswith('-SECTION') and abs(ins.dxf.xscale - 1.5) < 1e-3 for ins in inserts)


def test_v211_full_bridge_plan_wrap_rules_leader_pos_and_side_railing(tmp_path):
    """v2.11：多跨全橋上下構平面、主梁雙側彎折顯示與懸臂單側判斷、引線位置調整、側視圖隱藏護欄。"""
    import ezdxf
    from bridgerepair.core import cad_export, diaphragm, folders, section, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import DefectAnnotation, REPAIR_TYPE_REBAR, save_annotations, VIEW_PLAN
    from bridgerepair.core.annotation_wraps import allowed_wrap_sides, side_wrap_strips

    # 1. 多跨橋梁目錄包含「全橋上構平面」「全橋下構平面」
    cat2 = layout_catalog.drawing_catalog(span_count=3)
    kinds2 = [it.kind for it in cat2]
    assert sheet_layout.BLOCK_PLAN_UPPER_ALL in kinds2 and sheet_layout.BLOCK_PLAN_LOWER_ALL in kinds2
    cat1 = layout_catalog.drawing_catalog(span_count=1)
    assert sheet_layout.BLOCK_PLAN_UPPER_ALL not in [it.kind for it in cat1]

    # 2. 主梁寬度＝梁寬 → 啟動雙側彎折；懸臂緊貼左緣 → 只啟左側；緊貼右緣 → 只啟右側
    sec = section.compute_section_model({
        'spans': '2', 'length': '30', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_width': '0.3', 'girder_height': '0.9', 'deck': '0.25',
    })
    pm = diaphragm.compute_deck_plan_model(sec, None, span_index=1, span_count=2, span_lengths=[15.0, 15.0])
    g1 = pm.girders[0]
    a_g1 = DefectAnnotation(id='w1', view=VIEW_PLAN, span_index=1, x=g1.x_left, y=2.0, width=g1.width, height=1.5,
                            component_code=g1.code, wrap_left_m=0.20, wrap_right_m=0.20,
                            leader_side='left', leader_dx=-1.0, leader_dy=0.5, repair_type=REPAIR_TYPE_REBAR)
    assert allowed_wrap_sides(a_g1, pm) == (True, True)
    a_cant_l = DefectAnnotation(id='w2', view=VIEW_PLAN, span_index=1, x=0.0, y=3.0, width=0.5, height=1.0)
    assert allowed_wrap_sides(a_cant_l, pm) == (True, False)
    a_cant_r = DefectAnnotation(id='w3', view=VIEW_PLAN, span_index=1, x=8.0, y=3.0, width=0.5, height=1.0)
    assert allowed_wrap_sides(a_cant_r, pm) == (False, True)

    # 3. 1G1 雙側彎折在左側視圖與右側視圖皆可顯示（不再因 cx < fw/2 漏掉右側！）
    s_l = side_wrap_strips([a_g1], 'left', 1, full_width_m=8.5, girder_height_m=0.9, cantilever_m=sec.cantilever_width,
                           span_length_m=15.0, girder_code=g1.code)
    s_r = side_wrap_strips([a_g1], 'right', 1, full_width_m=8.5, girder_height_m=0.9, cantilever_m=sec.cantilever_width,
                           span_length_m=15.0, girder_code=g1.code)
    assert len(s_l) == 1 and len(s_r) == 1

    # 4. 全橋下構平面＋側視圖隱藏護欄 DXF 匯出無錯
    folder = folders.ensure(tmp_path / '04.雙跨全橋驗證')
    save_annotations(folder, [a_g1], ref_width_m=8.5)
    data = workspace.load(folder)
    excel_vals = {
        'spans': '2', 'length': '30', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_width': '0.3', 'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
    }
    plan = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15.0, span_count=2)
    plan.side_show_railing = False
    plan.blocks.append(sheet_layout.LayoutBlock(
        id=sheet_layout.BLOCK_PLAN_LOWER_ALL, kind=sheet_layout.BLOCK_PLAN_LOWER_ALL,
        label='全橋下構平面', page=1, x=4.0, y=6.0, width=11.5, height=33.0, visible=True,
    ))
    sl_blk = plan.block_of(sheet_layout.BLOCK_SIDE_LEFT)
    if sl_blk is not None:
        sl_blk.visible = True
    res = cad_export.export_zwcad_package(
        data, '雙跨全橋驗證', excel_vals, export_dir=tmp_path / 'out_v211', scale=100,
        include_photos=False, include_location=False, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert any('全橋橋面板平面圖' in t for t in texts)


def test_v212_custom_title_hatch_scale_and_defect_dim_filter(tmp_path):
    """v2.12：自訂圖名輸出、比例置於底下、填充比例依圖面比例縮放、緊貼構件不重複標註劣化尺寸。"""
    import ezdxf
    from bridgerepair.core import cad_export, diaphragm, folders, section, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import REPAIR_TYPE_REBAR, VIEW_PLAN, DefectAnnotation, save_annotations

    sec = section.compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_width': '0.4', 'girder_height': '0.9', 'deck': '0.25',
    })
    pm = diaphragm.compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[15.0])
    g1 = pm.girders[0]
    # 緊貼主梁（寬＝梁寬）→ 不應額外標註 40/100 劣化尺寸；橋面板中間（100×90）→ 應標註 100/90
    a_on_g = DefectAnnotation(id='d1', view=VIEW_PLAN, span_index=1, x=g1.x_left, y=3.0, width=g1.width, height=1.2,
                              target_no='No.1', repair_type=REPAIR_TYPE_REBAR)
    a_mid = DefectAnnotation(id='d2', view=VIEW_PLAN, span_index=1, x=2.2, y=10.0, width=1.0, height=0.9,
                             target_no='No.2', repair_type=REPAIR_TYPE_REBAR)
    folder = folders.ensure(tmp_path / '05.v212驗證橋')
    save_annotations(folder, [a_on_g, a_mid], ref_width_m=8.5)
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '15', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_width': '0.4', 'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
    }
    plan = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15.0, span_count=1)
    lo = plan.block_of(sheet_layout.BLOCK_PLAN_LOWER)
    assert lo is not None
    lo.custom_title = '自訂下構修復平面圖'
    res = cad_export.export_zwcad_package(
        data, 'v212驗證橋', excel_vals, export_dir=tmp_path / 'out_v212', scale=100,
        include_photos=False, include_location=False, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    texts = [e.dxf.text for e in msp if e.dxftype() == 'TEXT']
    assert '%%U自訂下構修復平面圖' in texts and '1:100' in texts
    dim_texts = [e.dxf.text for e in msp if e.dxftype() == 'TEXT' and e.dxf.layer == 'DIM']
    assert '90' in dim_texts       # 中間劣化高度 90cm 應標註
    assert '120' not in dim_texts  # 緊貼主梁的劣化高度 120cm 不應重複標註
    hatches = [e for e in msp if e.dxftype() == 'HATCH' and not e.dxf.solid_fill]
    assert hatches and all(abs(h.dxf.pattern_scale - 0.05) < 1e-3 for h in hatches)


def test_v214002_full_bridge_preview_callouts_clean_and_90deg_dims(tmp_path):
    """v2.14.002：全橋平面圖預覽依跨數計算、橋面清理置中、90° 保留 No.1 引線且尺寸恆在下左。"""
    import ezdxf
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import (
        DefectAnnotation, REPAIR_TYPE_CLEAN, REPAIR_TYPE_OTHER, VIEW_PLAN_UPPER, save_annotations,
    )

    plan = layout_catalog.build_default_layout(full_width_m=7.9, span_length_m=35.0, span_count=7, scale=100)
    cat = layout_catalog.drawing_catalog(7, [])
    item_all = next(it for it in cat if it.kind == sheet_layout.BLOCK_PLAN_UPPER_ALL)
    blk_all = layout_catalog.place_drawing(
        plan, item_all, 0,
        context={'full_width_m': 7.9, 'span_length_m': 35.0, 'span_count': 7},
    )
    assert blk_all.height > 240.0   # 7 跨總長（非單跨 35m）
    assert blk_all.scale_y < 0.30   # 長橋自動縮放進單頁預覽
    blk_all.rotation = 90

    a_rail = DefectAnnotation(
        id='r1', view=VIEW_PLAN_UPPER, span_index=1, x=0.0, y=4.0, width=0.3, height=6.0,
        target_no='No.1', repair_type=REPAIR_TYPE_OTHER, location_text='S1-4L~10L',
        deterioration='鋼管護欄變形', method='金屬橋欄杆更換', unit='m',
    )
    a_clean = DefectAnnotation(
        id='c1', view=VIEW_PLAN_UPPER, span_index=1, x=1.0, y=15.0, width=5.0, height=2.0,
        target_no='No.2', repair_type=REPAIR_TYPE_CLEAN,
    )
    folder = folders.ensure(tmp_path / '01.鹿窟三號橋')
    save_annotations(folder, [a_rail, a_clean], ref_width_m=7.9, flow_direction='L2R', flow_offset_rel=(0.15, -0.05))
    data = workspace.load(folder)
    assert data.flow_offset_rel == (0.15, -0.05)
    excel_vals = {
        'spans': '7', 'length': '246.5', 'full_width': '7.9', 'width_min': '7.5', 'width_max': '7.5',
        'distribution': '1*35+1*35.5+1*35+1*35.5+1*35+1*35.5+1*35',
        'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_count': '3',
        'girder_width': '0.4', 'girder_height': '1.6', 'deck': '0.25', 'railing': '0.85',
        'crossover': '清水溪',
    }
    res = cad_export.export_zwcad_package(
        data, '鹿窟三號橋', excel_vals, export_dir=tmp_path / 'out_v214002', scale=100,
        include_photos=False, include_location=False, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    # 1. 模型空間應包含 90° 全橋平面圖的 No.1 引線說明，且水流方向位於上方而非左側尺寸線上
    mt_texts = [e.plain_text() for e in msp if e.dxftype() == 'MTEXT']
    assert any('No.1' in t and 'S1-4L~10L' in t for t in mt_texts)
    flow_txts = [e for e in msp if e.dxftype() == 'TEXT' and e.dxf.text == '清水溪']
    bx0, by0 = plan.block_model_origin(blk_all)
    assert any(e.get_placement()[1].x > bx0 + 10.0 and e.get_placement()[1].y > by0 + 5.0 for e in flow_txts)
    # 2. 圖塊內：橋面清理置中於全橋中央（y≈0）、寬度尺寸(20/750/790)在圖塊上側、各跨實際跨長(3550/3500)與總長(24650)在左側
    all_blk = next(b for b in doc.blocks if 'PLAN_UPPER_ALL' in b.name)
    clean_mts = [e for e in all_blk if e.dxftype() == 'MTEXT' and '伸縮縫清理' in e.plain_text().replace('\n', '')]
    assert len(clean_mts) == 1
    assert abs(clean_mts[0].dxf.insert.y - clean_mts[0].dxf.width / 2.0) < 1.5      # 置中於全橋中央（左對齊起點位於 +width/2）
    assert clean_mts[0].dxf.width >= 8.0             # 90° 水平文字寬度充足，不擠成窄條
    dim_txts = [e for e in all_blk if e.dxftype() == 'TEXT' and e.dxf.layer == 'DIM']
    dim_vals = {e.dxf.text for e in dim_txts}
    assert {'20', '750', '790', '3500', '3550', '24650'}.issubset(dim_vals)
    assert '3521' not in dim_vals and '600' not in dim_vals
    dim_790 = [e for e in dim_txts if e.dxf.text == '790']
    assert dim_790 and dim_790[0].dxf.insert.y > 0   # 圖塊上側（逆時針轉 90° 後恆落於左側）
    dim_tot = [e for e in dim_txts if e.dxf.text == '24650']
    assert dim_tot and dim_tot[0].dxf.insert.x < 0   # 圖塊左側（逆時針轉 90° 後恆落於下側）


def test_v216_pe_seal_four_zone_edge_guard_and_cross_view_merge(tmp_path):
    """v2.16.000：整合四區固定骨架、技師圖記避讓、引線防切邊、A1/A2 投影虛線與跨視圖合併拉線。"""
    import ezdxf
    from bridgerepair.core import annotations as ann_mod
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_arrange
    from bridgerepair.core import layout_catalog

    # 1. 8 張照片 → 左上位置＋正下方說明 (Zone A2)、首頁 6 張 (2×3)、續頁頂部單列 2 張 (非 L 形)
    plan = layout_catalog.build_default_layout(
        full_width_m=9.0, span_length_m=14.0, span_count=1, photo_count=8, scale=100,
    )
    loc = plan.block_of(sheet_layout.BLOCK_LOCATION)
    notes = plan.block_of(sheet_layout.BLOCK_NOTES)
    assert loc is not None and notes is not None
    assert notes.page == 0 and abs(notes.x - loc.x) < 0.1 and notes.y + notes.height < loc.y
    assert not plan.block_hits_seal(notes)
    p0_ph = [b for b in plan.blocks_of(sheet_layout.BLOCK_PHOTO) if b.page == 0]
    p1_ph = [b for b in plan.blocks_of(sheet_layout.BLOCK_PHOTO) if b.page == 1]
    assert len(p0_ph) == 6 and len(p1_ph) == 2 and abs(p1_ph[0].y - p1_ph[1].y) < 1e-6

    # 2. 壓到技師執業圖記區時 check_issues 必報警示
    sec = plan.block_of(sheet_layout.BLOCK_SECTION)
    assert sec is not None
    sec.page, sec.x, sec.y = 0, 66.0, 4.5
    assert not plan.block_out_of_frame(sec) and plan.block_hits_seal(sec)
    assert any('技師執業圖記' in s for s in plan.check_issues())

    # 3. 連動對齊平面＋側視，並驗證跨視圖 A1/A2 虛線投影與共用 No.5 合併拉線（面積不重複計算）
    sl = plan.block_of(sheet_layout.BLOCK_SIDE_LEFT)
    sl.visible = True
    layout_arrange.apply_leader_standard_layout(plan)
    lo = plan.block_of(sheet_layout.BLOCK_PLAN_LOWER)
    assert lo.rotation == 90 and lo.page == sl.page and abs(lo.x - sl.x) < 1e-6
    assert not plan.block_hits_seal(lo) and not plan.block_hits_seal(sl)

    folder = folders.ensure(tmp_path / '04.合併投影橋')
    vals = {
        'spans': '1', 'length': '14', 'distribution': '1@14M',
        'full_width': '9.0', 'width_min': '8.0',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '1.0', 'girder_width': '0.35',
        'cantilever_width': '0.7', 'inner_slab_width': '2.0',
    }
    a_plan = ann_mod.DefectAnnotation(
        id='ann_p5', view=ann_mod.VIEW_PLAN, span_index=1,
        x=0.65, y=4.0, width=0.45, height=3.8, target_no='No.5', component_code='1G1',
    )
    a_side = ann_mod.DefectAnnotation(
        id='ann_s5', view=ann_mod.VIEW_SIDE_LEFT, span_index=1,
        x=4.0, y=0.2, width=3.8, height=0.45, side='L', target_no='No.5', component_code='1G1',
    )
    # 額外測試靠近右緣的單獨標註：文字應被防切邊保護夾在黃色內框右緣內
    a_edge = ann_mod.DefectAnnotation(
        id='ann_e6', view=ann_mod.VIEW_PLAN, span_index=1,
        x=1.0, y=10.0, width=1.0, height=0.6, target_no='No.6', component_code='1G1', leader_dx=35.0,
    )
    res = cad_export.export_zwcad_package(
        workspace.load(folder), '合併投影橋', vals,
        export_dir=folder / folders.BASIC / cad_export.EXPORT_SUBDIR,
        annotations=[a_plan, a_side, a_edge], layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    msp = doc.modelspace()
    mtexts = [e for e in msp if e.dxftype() == 'MTEXT']
    plain_mts = [e.plain_text() for e in mtexts]
    # 主梁側面與平面圖同一處（No.5）：引線說明只在平面圖寫一次、面積不重複，側視圖僅標編號與位置
    assert 'No.5 1G1-4L~7.8L' in [e.dxf.text for e in msp.query('TEXT')]
    merged = [t for t in plain_mts if 'No.5' in t]
    assert len(merged) == 1 and '0.45m*3.8m=1.71m²' in merged[0]
    # 靠近右緣的 No.6 引線 MTEXT 寬度與位置被鎖在黃框右緣內（不切邊）
    no6_ent = next(e for e in mtexts if 'No.6' in e.plain_text())
    assert no6_ent.dxf.insert.x + no6_ent.dxf.width <= plan.draw_rect[2] + 0.05
    # A1/A2 跨視圖垂直投影虛線（ox = lo_bx + 2.4）
    lo_ox = plan.block_model_origin(lo)[0] + 2.4
    dashed_xs = {
        round(e.dxf.start.x, 2) for e in msp.query('LINE')
        if e.dxf.layer == '4' and getattr(e.dxf, 'linetype', '') == 'DASHED'
        and abs(e.dxf.start.x - e.dxf.end.x) < 1e-4
    }
    assert round(lo_ox, 2) in dashed_xs and round(lo_ox + 14.0, 2) in dashed_xs


def test_v217_preview_dxf_and_bbox_overflow_audit():
    """v2.17.000：記憶體內同源 DXF 預覽建置與 ezdxf.bbox 實算壓框／切邊／壓圖記稽核。"""
    from bridgerepair.core import annotations as ann_mod
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_arrange
    from bridgerepair.core import layout_catalog

    vals = {
        'spans': '1', 'length': '18', 'distribution': '1@18M',
        'full_width': '8.5', 'width_min': '7.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'girder_height': '1.1', 'girder_width': '0.35',
        'cantilever_width': '0.7', 'inner_slab_width': '1.8',
    }
    anns = [
        ann_mod.DefectAnnotation(
            id='p1', view=ann_mod.VIEW_PLAN, span_index=1, component_code='1D1',
            target_no='No.1', x=2.0, y=5.0, width=1.2, height=0.8, leader_side='top',
        ),
    ]
    plan = layout_catalog.build_default_layout(
        full_width_m=8.5, span_length_m=18.0, span_count=1,
        girder_height_m=1.1, pier_height_m=3.5, annotation_count=1, scale=100,
    )
    layout_arrange.apply_leader_standard_layout(plan, annotation_count=1)

    # 1. 標準純拉線排版：零磁碟寫入建出有效 DXF，且實算無任何壓框或切邊
    doc, active = cad_export.build_preview_dxf_doc(
        None, '實圖檢核橋', vals, scale=100, annotations=anns,
        include_location=True, include_photos=True, layout_plan=plan,
    )
    assert len(doc.audit().errors) == 0
    assert cad_export.audit_dxf_page_overflows(doc, active, 0) == []

    # 2. 故意將橫斷面移壓右下技師圖記，並加入超出黃框右緣的文字 → 稽核必精準回報兩類警示
    sec = plan.block_of(sheet_layout.BLOCK_SECTION)
    assert sec is not None
    sec.page, sec.x, sec.y = 0, 68.0, 4.8
    doc2, active2 = cad_export.build_preview_dxf_doc(
        None, '實圖檢核橋', vals, scale=100, annotations=anns,
        include_location=True, include_photos=True, layout_plan=plan,
    )
    mt = doc2.modelspace().add_mtext(
        '超長測試文字確認是否超出黃框右緣',
        dxfattribs={'layer': '2', 'char_height': 0.55, 'width': 8.0, 'attachment_point': 1},
    )
    mt.set_location((76.5, 30.0))
    hits = cad_export.audit_dxf_page_overflows(doc2, active2, 0)
    reasons = ' '.join(h['reason'] for h in hits)
    assert '壓到技師執業圖記' in reasons
    assert '超出黃框右緣' in reasons









def test_cad_photo_caption_manual_link_and_leader_merge():
    """備註彈窗手動帶入的照片關聯：檔名含底線／排序編號／舊 No.x 仍正確對應；引線群組合併不混用各編號照片。"""
    from bridgerepair.core.annotations import DefectAnnotation
    from bridgerepair.core.annotation_merge import merge_annotations_leader
    from bridgerepair.core.cad.sheet import format_cad_photo_caption

    def cap(fn, anns):
        caption = fn.rsplit('.', 1)[0].replace('_', ' ').strip()   # 同 collect_other_photos
        return format_cad_photo_caption(f'%%U{caption}', anns, fn)

    for fn, body in (('S1G1剝落.jpg', 'S1G1剝落'), ('01.S1G1剝落.jpg', 'S1G1剝落'), ('01_S1G1剝落.jpg', 'S1G1剝落'),
                     ('S1G1_剝落.jpg', 'S1G1 剝落'), ('No.1 S1G1剝落.jpg', 'S1G1剝落')):
        anns = [DefectAnnotation(id='a', target_no='No.1', location_text='S2橋面板'),
                DefectAnnotation(id='b', target_no='No.2', location_text='S3橋面板', photo_refs=[fn])]
        assert cap(fn, anns) == f'%%UNo.2 {body}', fn
    # 未手動關聯：依維修位置比對（舊行為）
    anns = [DefectAnnotation(id='a', target_no='No.1', location_text='S2橋面板'),
            DefectAnnotation(id='b', target_no='No.2', location_text='S3橋面板')]
    assert cap('02_S3橋面板剝落.jpg', anns) == '%%UNo.2 S3橋面板剝落'
    # 同一照片關聯兩個編號
    anns = [DefectAnnotation(id='a', target_no='No.1', photo_refs=['X.jpg']),
            DefectAnnotation(id='b', target_no='No.2', photo_refs=['X.jpg'])]
    assert cap('X.jpg', anns) == '%%UNo.1、No.2 X'

    # 引線群組合併（保留各自編號）：照片關聯各自保留
    a1 = DefectAnnotation(id='a', target_no='No.1', photo_refs=['P1.jpg'])
    a2 = DefectAnnotation(id='b', target_no='No.2', photo_refs=['P2.jpg'])
    assert merge_annotations_leader([a1, a2], ['a', 'b'], unify_no=False) == 2
    assert a1.leader_group and a1.leader_group == a2.leader_group
    assert a1.photo_refs == ['P1.jpg'] and a2.photo_refs == ['P2.jpg']
    assert cap('P2.jpg', [a1, a2]) == '%%UNo.2 P2' and cap('P1.jpg', [a1, a2]) == '%%UNo.1 P1'
    # 統一編號合併：同一編號共用全部照片
    b1 = DefectAnnotation(id='a', target_no='No.1', photo_refs=['P1.jpg'])
    b2 = DefectAnnotation(id='b', target_no='No.2', photo_refs=['P2.jpg'])
    merge_annotations_leader([b1, b2], ['a', 'b'], unify_no=True)
    assert b2.target_no == 'No.1' and b1.photo_refs == b2.photo_refs == ['P1.jpg', 'P2.jpg']


def test_annotation_volume_depth_and_formula():
    """損傷體積：修補深度 × 面積（含 90° 轉折）；m³ 計價、面積附體積算式、合計與存檔還原、檢測備註解析深度。"""
    from bridgerepair.core.annotations import (
        UNIT_M3, VIEW_PLAN, DefectAnnotation, parse_depth_from_text, summarize_annotations, summary_text)
    from bridgerepair.core.cad.callout_text import group_quantity_formula

    a = DefectAnnotation(id='a', view=VIEW_PLAN, width=0.5, height=0.5, depth_m=0.05)
    assert a.area_m2 == 0.25 and a.volume_m3 == 0.01 and a.quantity_text() == '0.25m²'
    assert a.quantity_detail_text() == '0.25m²，V=0.01m³'
    # 面積計價有深度：引線算式附體積；合計先以完整小數加總再四捨五入取 2 位（0.0125*3=0.0375→0.04，而非 0.01*3）
    assert group_quantity_formula([a, a]) == 'A=0.5m*0.5m*2=0.50m²；V=0.5m*0.5m*0.05m*2=0.03m³'
    assert group_quantity_formula([a, a, a]).endswith('V=0.5m*0.5m*0.05m*3=0.04m³')
    # 平面圖 90° 轉折納入展開寬
    w = DefectAnnotation(id='w', view=VIEW_PLAN, width=0.5, height=2.0, wrap_left_m=0.25, wrap_right_m=0.25,
                         depth_m=0.1, unit=UNIT_M3)
    assert w.quantity == 0.2 and w.quantity_text() == '0.20m³'
    assert group_quantity_formula([w]) == 'V=(0.5m+0.25m*2)*2m*0.1m=0.20m³'
    # 無深度：維持原面積算式
    assert group_quantity_formula([DefectAnnotation(id='b', width=1.0, height=0.6)]) == 'A=1m*0.6m=0.60m²'
    # 合計：m³ 計價者不混入 m² 合計，體積另列
    s = summarize_annotations([a, w])
    rebar = s['by_type']['鋼筋外露修補']
    assert rebar['quantity'] == 0.25 and rebar['volume_m3'] == 0.21 and s['total_volume_m3'] == 0.21
    assert '體積 0.21 m³' in summary_text([a, w])
    assert summarize_annotations([a, a, a])['total_volume_m3'] == 0.04
    # 存檔還原
    back = DefectAnnotation.from_dict(w.to_cad_dict(8.5))
    assert back.depth_m == 0.1 and back.unit == UNIT_M3 and back.volume_m3 == 0.2
    assert DefectAnnotation.from_dict({'id': 'x'}).depth_m == 0.0
    # 檢測備註解析深度
    assert parse_depth_from_text('1.2m*0.8m*5cm') == 0.05
    assert parse_depth_from_text('剝落 深3cm') == 0.03
    assert parse_depth_from_text('厚度 0.05m') == 0.05
    assert parse_depth_from_text('80cm×50cm×6') == 0.06
    assert parse_depth_from_text('1.2m*0.8m') == 0.0


def test_count_unit_annotations_skip_size_dims():
    """以「處／座」計數的缺失（例 木本植生）不標範圍尺寸；手動改為 m²／m 計價者照常標註。"""
    from bridgerepair.core.annotations import (
        REPAIR_TYPE_CLEAN, REPAIR_TYPE_CRACK, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, UNIT_M2, VIEW_SECTION, DefectAnnotation)
    from bridgerepair.core.cad.callouts import _annotation_needs_dims

    def ann(rtype, **kw):
        return DefectAnnotation(id='a', view=VIEW_SECTION, x=1.0, y=1.0, repair_type=rtype, **kw)

    assert not ann(REPAIR_TYPE_VEG).needs_size_dims
    assert not ann(REPAIR_TYPE_CLEAN).needs_size_dims
    assert ann(REPAIR_TYPE_REBAR).needs_size_dims and ann(REPAIR_TYPE_CRACK).needs_size_dims
    assert ann(REPAIR_TYPE_VEG, unit=UNIT_M2).needs_size_dims
    assert not ann(REPAIR_TYPE_CLEAN, unit=UNIT_M2).needs_size_dims   # 橋面清理不論單位皆不標尺寸
    assert _annotation_needs_dims(ann(REPAIR_TYPE_VEG), None, 8.5) is False
    assert _annotation_needs_dims(ann(REPAIR_TYPE_REBAR), None, 8.5) is True


def test_v221_support_labels_clearance_chain_and_abutment_elevation(tmp_path):
    """v2.21.000：平面支承文字、梁下淨高自梁底起算、橋台立面圖出圖（上方合併尺寸、側面尺寸在構件外側）。"""
    import ezdxf
    from bridgerepair.core import abutment as ab
    from bridgerepair.core import cad_export
    from bridgerepair.core import pier as pr
    from bridgerepair.core import sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.diaphragm import support_end_label
    from bridgerepair.core.section import KIND_T_GIRDER, SectionModel

    assert support_end_label('橋台 A1', upper=False) == 'A1橋台'
    assert support_end_label('橋台 A2', upper=True) == 'A2'
    assert support_end_label('橋墩 P1', upper=True) == 'P1'

    sec = SectionModel()
    sec.kind = KIND_T_GIRDER
    sec.full_width = 9.0
    sec.girder_height = 1.2
    sec.deck_thickness = 0.2
    a = ab.compute_abutment_model(sec, {'abut_type': '重力式'}, clearance_m=3.0)
    # 梁下淨高 3m＝支承 15＋H2 40＋剩餘 245
    assert abs(a.girder_bottom_y - 3.0) < 1e-9 and abs(a.seat_y - 2.85) < 1e-9
    assert abs(a.remaining_h - 2.45) < 1e-9
    chain = ab.abutment_clearance_chain(a)
    assert [c[2] for c in chain] == ['支承 15', f'{a.ledge_label}=40', '245']
    assert abs(sum(hi - lo for hi, lo, _l, _m in chain) - 3.0) < 1e-9
    lo, hi = ab.profile_x_extent(a, a.seat_y + 0.01, a.backwall_top_y)
    assert abs(lo - a.seat_w) < 1e-9 and hi >= a.seat_w + a.backwall_w - 1e-9   # 重力式背面有斜率
    assert not a.dim_flip
    assert ab.compute_abutment_model(sec, {'dim_flip': True}, clearance_m=3.0).dim_flip

    cat = {i.key: i for i in layout_catalog.drawing_catalog(1, [])}
    assert cat['abut_elev_a1'].title == 'A1橋台側視圖' and cat['abut_elev_a2'].ref == 2
    plan = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=15.0, span_count=1, scale=100)
    for b in plan.blocks:
        b.visible = False
    plan.page_count = 1
    for key in ('abut_elev_a1', 'abut_elev_a2'):
        layout_catalog.place_drawing(plan, cat[key], 0, context={'full_width_m': 9.0, 'span_length_m': 15.0, 'clearance_m': 3.0})
    from bridgerepair.core import folders, workspace
    folder = folders.ensure(tmp_path / '01.測試橋')
    ev = {'spans': '1', 'length': '15', 'distribution': '1@15M', 'full_width': '9.0', 'girder_type': 'T型梁',
          'girder_material': '鋼筋混凝土', 'girder_count': '4', 'girder_height': '1.2', 'girder_width': '0.4',
          'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2', 'height_now': '3.0',
          'abutment_data': ab.format_abutment_spec({'abut_type': '重力式'}),
          'pier_data': pr.format_pier_spec({'has_anti_fall': False})}
    res = cad_export.export_zwcad_package(workspace.load(folder), '測試橋', ev, export_dir=tmp_path / 'cad',
                                          layout_plan=plan)
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() in ('TEXT', 'MTEXT')]
    joined = '\n'.join(texts)
    assert 'A1橋台側視圖' in joined and 'A2橋台側視圖' in joined
    assert any(t == '90' for t in texts)                       # B2 60＋背牆 30 合併
    assert not any(t.startswith('B2=') for t in texts)
    assert any('梁下淨高300' in t for t in texts) and any(t == '245' for t in texts)


def test_v221_diaphragm_tags_side_break_and_section_railing(tmp_path):
    """v2.21.000：橫斷面 A1／A2 頭尾橫隔梁編號、取消護欄、側視圖水平折斷線（出圖排版設定保存）。"""
    import ezdxf
    from bridgerepair.core import abutment as ab
    from bridgerepair.core import cad_export, folders, workspace
    from bridgerepair.core import pier as pr
    from bridgerepair.core import sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.diaphragm import compute_deck_plan_model, end_diaphragm_tags
    from bridgerepair.core.section import compute_section_model

    vals = {'full_width': '9.0', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '4',
            'girder_height': '1.2', 'girder_width': '0.4', 'cantilever_width': '0.7', 'inner_slab_width': '2.0',
            'deck': '0.2'}
    sec = compute_section_model(vals)
    p1 = compute_deck_plan_model(sec, None, span_index=1, span_count=2, span_lengths=[15, 15])
    p2 = compute_deck_plan_model(sec, None, span_index=2, span_count=2, span_lengths=[15, 15])
    a1 = [c for _x0, _x1, c in end_diaphragm_tags(p1, at_start=True)]
    a2 = [c for _x0, _x1, c in end_diaphragm_tags(p2, at_start=False)]
    assert a1[0] == '1D1-1' and all(c.startswith('1D1-') for c in a1)
    assert a2 and all(c.startswith('2D') for c in a2) and a2 != a1
    assert end_diaphragm_tags(None) == []

    assert sl.normalize_side_break_m(0) == 0.0 and sl.normalize_side_break_m('x') == sl.DEFAULT_SIDE_BREAK_M
    assert sl.normalize_side_break_m(0.1) == 0.3
    plan = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=15.0, span_count=2, scale=100)
    plan.side_break_m = 0.8
    plan.section_show_railing = False
    back = sl.SheetLayoutPlan.from_dict(plan.to_dict())
    assert back.side_break_m == 0.8 and back.section_show_railing is False
    for b in plan.blocks:
        b.visible = False
    plan.page_count = 1
    cat = {i.key: i for i in layout_catalog.drawing_catalog(2, [])}
    for key in ('section_abut_a1', 'section_abut_a2', 'side_left'):
        layout_catalog.place_drawing(plan, cat[key], 0, context={'full_width_m': 9.0, 'span_length_m': 15.0})
    folder = folders.ensure(tmp_path / '01.測試橋')
    ev = dict(vals, spans='2', length='30', distribution='2@15M', railing='0.85', height_now='3.0',
              abutment_data=ab.format_abutment_spec({'abut_type': '重力式'}),
              pier_data=pr.format_pier_spec({'has_anti_fall': False}))
    res = cad_export.export_zwcad_package(workspace.load(folder), '測試橋', ev, export_dir=tmp_path / 'cad',
                                          layout_plan=plan)
    doc = ezdxf.readfile(str(res.dxf_path))
    assert len(doc.audit().errors) == 0
    texts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert '1D1-2' in texts and any(t.startswith('2D') for t in texts)
    assert 'A1橋台' in texts and 'A2橋台' in texts
    assert '85' not in texts                         # 橫斷面不畫護欄高 85
    assert '板厚20' in texts and '護欄85' in texts      # 側視圖：護欄與板厚分開標註


def test_v221001_callout_line_breaks_formula_wrap_and_cantilever_code():
    """v2.21.001：維修位置含斷句時合併引線不殘留重複行；過長算式斷行保留總和；懸臂端預設 S1-L／S1-R。"""
    from bridgerepair.core.annotations import DefectAnnotation, detect_plan_component
    from bridgerepair.core.cad.callout_text import format_group_callout, wrap_callout_for_cad, wrap_formula_lines
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model

    a = DefectAnnotation(id='a', view='plan', x=0.0, y=0.0, width=1.0, height=3.0, target_no='No.5',
                         location_text='S1-L,\n1S1-1孔、\n1S1-2孔\n1S2-1孔、\n1S2-2孔')
    b = DefectAnnotation(id='b', view='plan', x=2.0, y=0.0, width=2.4, height=6.5, target_no='No.5',
                         location_text='S1-L,\n1S1-1孔、\n1S1-2孔\n1S2-1孔、\n1S2-2孔')
    txt = format_group_callout([a, b], 9.0)
    lines = txt.split('\n')
    assert lines[0] == 'No.5' and lines[1] == '維修位置:S1-L,'
    assert sum(ln.startswith('劣化類型') for ln in lines) == 1
    assert sum(ln.startswith('A=') for ln in lines) == 1 and lines[-1].startswith('A=')
    assert lines.count('1S2-2孔') == 1

    long = 'A=1m*3m+2.4m*6.5m*2+2.4m*3m+0.2m*6.5m*2+1m*1m=29.40m²'
    wrapped = wrap_formula_lines(long, 20, len)
    assert all(len(ln) <= 20 for ln in wrapped.split('\n'))
    assert wrapped.replace('\n', '') == long and wrapped.split('\n')[-1].endswith('29.40m²')
    wrapped = wrap_callout_for_cad('維修位置:很長的中文說明文字不含算式符號', 0.3, 2.0)      # v7.00.001 起中文長行也先斷好
    assert '\n' in wrapped and wrapped.replace('\n', '') == '維修位置:很長的中文說明文字不含算式符號'

    sec = compute_section_model({'full_width': '9.0', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
                                 'girder_count': '4', 'girder_height': '1.2', 'girder_width': '0.4',
                                 'cantilever_width': '0.7', 'inner_slab_width': '2.0', 'deck': '0.2'})
    pm = compute_deck_plan_model(sec, None, span_index=2, span_count=2, span_lengths=[15, 15])
    assert detect_plan_component(pm, 0.05, 5.0, 0.4, 2.0) == 'S2-L'
    assert detect_plan_component(pm, 8.55, 5.0, 0.4, 2.0) == 'S2-R'
    assert detect_plan_component(pm, 1.5, 5.0, 1.0, 2.0).startswith('2S')


def test_v222_component_pick_location_codes_and_abutment_section_groups(tmp_path):
    """v2.22.000：點選構件（梯形懸臂隔梁、主梁底面扣 B2）、主梁位置代碼、橫斷面 A1／A2 獨立圖面與 DXF。"""
    import ezdxf
    from bridgerepair.core import cad_export, folders, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import (
        VIEW_PLAN, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT, DefectAnnotation, is_section_abut_group,
    )
    from bridgerepair.core.cad.callout_text import format_group_callout, group_quantity_formula
    from bridgerepair.core.component_pick import (
        apply_shape, detect_shape_code, plan_component_shapes, section_component_shapes, shape_at,
    )
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model

    # 1. 橫斷面構件：梯形懸臂隔梁面積＝(隔梁高＋端部高)/2×寬；重疊時取較小構件（隔梁優先於主梁）
    shapes = section_component_shapes(
        girders=[(1.0, 1.4, 'G1'), (3.85, 4.25, 'G2')], girder_h=1.0, diaphragm_h=0.8,
        tags=[(0.0, 1.0, '1D1-1'), (1.4, 3.85, '1D1-2')], cants=[(0.0, 1.0, True, 0.1)], span_no=1,
    )
    trap = next(s for s in shapes if s.kind == 'cant_diaphragm')
    assert trap.code == '1D1-1' and abs(trap.area - 0.45) < 1e-9 and trap.formula == '(0.8m+0.1m)/2*1m'
    assert shape_at(shapes, 0.9, 0.9).code == '1D1-1'
    assert shape_at(shapes, 0.1, 0.25) is None              # 梯形斜邊下方（端部高 0.1）不屬於隔梁
    assert detect_shape_code(shapes, 2.0, 0.5, 0.6, 0.3) == '1D1-2'
    assert detect_shape_code(shapes, 1.05, 0.1, 0.3, 0.2) == '1G1'
    assert section_component_shapes(girders=[(1.0, 1.4, 'G1')], girder_h=1.0, diaphragm_h=-1)[0].code == '1G1'

    ann = DefectAnnotation(id='a1', view=VIEW_SECTION, target_no='No.1', output_group='A1')
    apply_shape(ann, trap)
    assert ann.shape_valid and ann.area_m2 == 0.45 and ann.component_code == '1D1-1'
    assert 'A=(0.8m+0.1m)/2*1m=0.45m²' in format_group_callout([ann], 8.1)
    ann.depth_m = 0.05
    assert group_quantity_formula([ann]).endswith('V=(0.8m+0.1m)/2*1m*0.05m=0.02m³')
    moved = DefectAnnotation.from_dict(ann.to_cad_dict(8.1))
    assert moved.shape_valid and moved.shape_poly == ann.shape_poly
    moved.x += 0.5                                            # 移動後改回一般框面積
    assert not moved.shape_valid and moved.area_m2 == round(moved.width * moved.height, 2)

    # 2. 平面圖主梁：底面扣兩端 B2（橋座／帽梁投影）、兩側面全長
    sec = compute_section_model({'spans': '1', 'length': '15', 'full_width': '8.1', 'girder_type': 'T型梁',
                                 'girder_count': '3', 'girder_height': '1.0', 'girder_width': '0.4',
                                 'cantilever_width': '1.0', 'inner_slab_width': '2.45', 'deck': '0.2'})
    pm = compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[15.0],
                                 abut_backwall_m=0.3, abut_seat_m=0.6)
    g1 = next(s for s in plan_component_shapes(pm, 1.0) if s.kind == 'girder_plan')
    bot = (pm.girder_y1_m - pm.end_cap_m) - (pm.girder_y0_m + pm.start_cap_m)
    side = pm.girder_y1_m - pm.girder_y0_m
    assert abs(g1.area - (0.4 * bot + 2 * 1.0 * side)) < 1e-6 and g1.wrap_l == 1.0
    pa = DefectAnnotation(id='p1', view=VIEW_PLAN, target_no='No.2')
    apply_shape(pa, g1)
    assert abs(pa.y - (pm.girder_y0_m + pm.start_cap_m)) < 0.01 and pa.component_code == '1G1'
    assert format_group_callout([pa], 8.1).splitlines()[-1].startswith('A=0.4m*')

    # 3. 主梁位置代碼：自背牆端（Y=0）起算 1G1-3~5；側視單側 1G1-3L~5L；非主梁不套用
    a = DefectAnnotation(id='g', view=VIEW_PLAN, y=3.0, height=2.0, component_code='1G1', wrap_left_m=1.0)
    assert a.location_code() == '1G1-3~5'
    assert '維修位置:1G1-3~5' in format_group_callout([a], 8.1)
    sl_ = DefectAnnotation(id='s', view=VIEW_SIDE_LEFT, x=3.0, width=2.0, component_code='1G1')
    sr_ = DefectAnnotation(id='r', view=VIEW_SIDE_RIGHT, x=2.5, width=1.25, component_code='2G3')
    assert sl_.location_code() == '1G1-3L~5L' and sr_.location_code() == '2G3-2.5R~3.75R'
    assert DefectAnnotation(id='d', view=VIEW_PLAN, component_code='1D1-2').location_code() == ''

    # 4. 橫斷面 A1／A2 分組：不列為一般分組圖面、引線欄寬算在橋台端橫斷面；DXF 只畫在 A1 橋台端橫斷面
    ann_a1 = DefectAnnotation(id='s1', view=VIEW_SECTION, x=0.2, y=0.5, width=0.6, height=0.3,
                              target_no='No.7', output_group='A1')
    plain = DefectAnnotation(id='s2', view=VIEW_SECTION, x=3.0, y=0.3, width=0.5, height=0.3, target_no='No.8')
    assert is_section_abut_group(ann_a1) and not is_section_abut_group(plain)
    assert layout_catalog.output_groups_of([ann_a1, plain]) == []
    assert sheet_layout.callout_block_kinds([ann_a1]) == (sheet_layout.BLOCK_SECTION_ABUT,)
    assert layout_catalog.group_drawing_title(sheet_layout.BLOCK_PLAN_LOWER, 1, '橋面板', 2) == 'S1橋面板修復平面示意圖'

    cat = {i.key: i for i in layout_catalog.drawing_catalog(1, [])}
    plan = layout_catalog.build_default_layout(full_width_m=8.1, span_length_m=15)
    layout_catalog.place_drawing(plan, cat['section_abut_a1'], 0, context={'full_width_m': 8.1, 'span_length_m': 15.0})
    folder = folders.ensure(tmp_path / '08.橋台分組橋')
    excel_vals = {'spans': '1', 'length': '15', 'full_width': '8.1', 'girder_type': 'T型梁', 'girder_count': '3',
                  'girder_height': '1.0', 'girder_width': '0.4', 'cantilever_width': '1.0', 'inner_slab_width': '2.45',
                  'deck': '0.2', 'railing': '0.85'}
    trap_ann = DefectAnnotation(id='s3', view=VIEW_SECTION, target_no='No.9', output_group='A1')
    apply_shape(trap_ann, trap)
    res = cad_export.export_zwcad_package(workspace.load(folder), '橋台分組橋', excel_vals, export_dir=tmp_path / 'out',
                                          scale=100, annotations=[ann_a1, plain, trap_ann], include_photos=False,
                                          include_location=False, layout_plan=plan)
    msp = ezdxf.readfile(str(res.dxf_path)).modelspace()
    texts = [e.plain_text() if e.dxftype() == 'MTEXT' else e.dxf.text for e in msp if e.dxftype() in ('MTEXT', 'TEXT')]
    assert sum(1 for t in texts if t.startswith('No.7')) == 1
    assert sum(1 for t in texts if t.startswith('No.8')) == 1
    assert any('(0.8m+0.1m)/2*1m' in t for t in texts)
    # 梯形外形以多邊形繪製（非矩形：4 點中 y 值有 3 種以上）
    polys = [e for e in msp.query('LWPOLYLINE') if e.dxf.layer == '2']
    assert any(len({round(p[1], 3) for p in e.get_points()}) >= 3 for e in polys)


def test_v225_quantity_split_by_method_and_user_default_methods():
    """v2.25.000：同種類依維修工法分開計算數量；可自訂預設工法（第一項＝工法空白標註的預設）。"""
    from bridgerepair.core.annotations import (
        REPAIR_TYPE_CRACK, REPAIR_TYPE_REBAR, DefectAnnotation, builtin_method_options, default_method,
        method_options, method_short, set_user_method_options, summarize_annotations, summary_text,
    )
    uhpc = 'UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b'
    anns = [
        DefectAnnotation(id='1', width=1.0, height=1.0),
        DefectAnnotation(id='2', width=0.5, height=1.0),
        DefectAnnotation(id='3', width=2.0, height=1.0, method=uhpc),
        DefectAnnotation(id='4', width=1.0, height=0.5, repair_type=REPAIR_TYPE_CRACK),
    ]
    bt = summarize_annotations(anns)['by_type']
    rebar = bt[REPAIR_TYPE_REBAR]
    assert rebar['quantity'] == 3.5
    by_m = {m['short']: (m['count'], m['quantity']) for m in rebar['by_method']}
    assert by_m == {'混凝土剝落(鋼筋裸露)修補': (2, 1.5), 'UHPC混凝土剝落(鋼筋裸露)修補': (1, 2.0)}
    txt = summary_text(anns)
    assert '鋼筋外露・混凝土剝落(鋼筋裸露)修補 2 處（合計 1.50 m²）' in txt
    assert '鋼筋外露・UHPC混凝土剝落(鋼筋裸露)修補 1 處（合計 2.00 m²）' in txt
    assert '混凝土裂縫 1 處' in txt and '・' not in txt.split('｜')[-1]     # 單一工法照舊不拆
    assert method_short('裂縫修補，詳圖ST-1\n(含灌注)') == '裂縫修補'

    try:
        clean = set_user_method_options({REPAIR_TYPE_REBAR: ['自訂修補', ' ', '自訂修補', 'UHPC'], 'bogus': ['x']})
        assert clean == {REPAIR_TYPE_REBAR: ['自訂修補', 'UHPC']}
        assert default_method(REPAIR_TYPE_REBAR) == '自訂修補'
        assert method_options(REPAIR_TYPE_REBAR) == ('自訂修補', 'UHPC')
        assert anns[0].texts()[1] == '自訂修補' and anns[2].texts()[1] == uhpc    # 已填工法者不受影響
        assert default_method(REPAIR_TYPE_CRACK) == '裂縫寬度大於0.3mm修補'       # 其他種類沿用內建
    finally:
        set_user_method_options({})
    assert default_method(REPAIR_TYPE_REBAR) == '混凝土剝落(鋼筋裸露)修補，詳圖ST-9a'
    assert uhpc in builtin_method_options(REPAIR_TYPE_REBAR)


def test_v225001_nj_type_b_side_view_step_line():
    """v2.25.001：紐澤西 TYPE-B 護欄於側視圖距護欄頂 0.40m 加畫外凸折線（畫面與 DXF）；其他型式不加。"""
    import ezdxf
    from bridgerepair.core.cad.view_side import _draw_side_elevation
    from bridgerepair.core.diaphragm import DeckPlanModel
    from bridgerepair.core.section import (
        RAILING_NJ_A, RAILING_NJ_B, RAILING_NJ_B_PIPE, RAILING_OPEN_2PIPE, SectionModel, side_railing_lines,
    )

    assert side_railing_lines(RAILING_NJ_B, 0.85) == [0.45]
    assert side_railing_lines('紐澤西護欄 TYPE-B', 0.75) == [0.35]
    assert side_railing_lines(RAILING_NJ_B_PIPE, 1.10) == [round(1.10 * 0.72 - 0.40, 4)]
    assert side_railing_lines(RAILING_NJ_A, 0.85) == [] and side_railing_lines(RAILING_OPEN_2PIPE, 1.0) == []
    assert side_railing_lines(RAILING_NJ_B, 0.40) == []

    def horiz_lines(rail_type):
        doc = ezdxf.new()
        msp = doc.modelspace()
        sec = SectionModel(railing_type=rail_type, railing_height=0.75, deck_thickness=0.2, girder_height=1.1,
                           full_width=8.1)
        _draw_side_elevation(msp, sec, DeckPlanModel(span_length_m=15.0), 0.0, 0.0, [], scale=100, k=1.0)
        return [e for e in msp if e.dxftype() == 'LINE' and abs(e.dxf.start.y - e.dxf.end.y) < 1e-9]

    base = horiz_lines(RAILING_NJ_A)
    with_b = horiz_lines(RAILING_NJ_B)
    extra = len(with_b) - len(base)
    assert extra == 1
    ys = {round(e.dxf.start.y, 4) for e in with_b} - {round(e.dxf.start.y, 4) for e in base}
    assert len(ys) == 1


def test_v225002_custom_titles_for_sections_detail_and_abutments(tmp_path):
    """v2.25.002：橫斷面圖（一般／A1、A2 橋台端）、主梁橋面板修復示意圖、橋台立面圖的自訂圖名皆帶入 DXF（原本只有分組橫斷面會帶入）。"""
    import ezdxf
    from bridgerepair.core import cad_export, folders, sheet_layout, workspace
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import save_annotations

    folder = folders.ensure(tmp_path / '05.v2252驗證橋')
    save_annotations(folder, [], ref_width_m=8.5)
    data = workspace.load(folder)
    excel_vals = {
        'spans': '1', 'length': '15', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_width': '0.4', 'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
    }
    plan = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15.0, span_count=1)
    want = {}
    for kind, ref, title in ((sheet_layout.BLOCK_SECTION, 0, '自訂橫斷面圖'),
                             (sheet_layout.BLOCK_SECTION_DETAIL, 0, '自訂修復示意圖'),
                             (sheet_layout.BLOCK_SECTION_ABUT, 1, '自訂A1端橫斷面'),
                             (sheet_layout.BLOCK_ABUT_ELEV, 2, '自訂A2立面')):
        blk = next((b for b in plan.blocks_of(kind) if b.ref_no == ref), None) if ref else plan.block_of(kind)
        if blk is None:
            blk = sheet_layout.LayoutBlock(id=sheet_layout.block_id_for(kind, ref), kind=kind, label=title, page=0,
                                           x=4.0, y=6.0, width=14.0, height=10.0, ref=ref)
            plan.blocks.append(blk)
        blk.visible = True
        blk.custom_title = title
        want[kind] = title
    res = cad_export.export_zwcad_package(
        data, 'v2252驗證橋', excel_vals, export_dir=tmp_path / 'out', scale=100,
        include_photos=False, include_location=False, layout_plan=plan,
    )
    doc = ezdxf.readfile(str(res.dxf_path))
    texts = set()
    for layout in [doc.modelspace(), *doc.blocks]:
        texts.update(e.dxf.text for e in layout if e.dxftype() == 'TEXT')
    for kind, title in want.items():
        assert f'%%U{title}' in texts, (kind, title)
    assert '%%U主梁、橋面板修復示意圖(橫斷面)' not in texts
    assert not any(t.startswith('%%US1 橫斷面圖') for t in texts)


def test_v227_repair_root_auto_matches_bridge_folder(tmp_path):
    """v2.27.000：設定維修資料夾根目錄後，未個別設定的橋梁自動使用根目錄內同名資料夾（兩層內）；
    找不到時匯出到 {根目錄}\\{橋名}\\cad_export；個別設定優先。"""
    from bridgerepair.core import folders, workspace

    root = tmp_path / '維修成果'
    (root / '斗六' / '三和橋' / '05.otherPic').mkdir(parents=True)
    (root / '斗六' / '三和橋' / '04.location').mkdir(parents=True)
    (root / '19-053 四湖N40').mkdir(parents=True)

    def bridge(name, **meta):
        f = folders.ensure(tmp_path / 'work' / name)
        workspace.save_meta(f, name=name, **meta)
        return f

    f1 = bridge('三和橋')
    f2 = bridge('四湖N40', code='19-053')
    f3 = bridge('新橋')
    f4 = bridge('三和橋-631')
    try:
        workspace.set_repair_root('')
        assert workspace.load(f1).repair_folder is None
        workspace.set_repair_root(str(root))
        d1 = workspace.load(f1)
        assert d1.repair_folder == root / '斗六' / '三和橋' and d1.repair_folder_source == 'auto'
        assert d1.other_photos == root / '斗六' / '三和橋' / '05.otherPic'
        assert d1.cad_export_dir() == root / '斗六' / '三和橋' / 'cad_export'
        assert workspace.load(f2).repair_folder == root / '19-053 四湖N40'
        d3 = workspace.load(f3)
        assert d3.repair_folder is None
        assert d3.cad_export_dir() == root / '新橋' / 'cad_export'          # 找不到：依橋名建立
        assert workspace.load(f4).repair_folder == root / '斗六' / '三和橋'   # 去掉 -631 尾碼後唯一符合
        manual = tmp_path / '個別'
        manual.mkdir()
        workspace.set_repair_folder(f1, str(manual))
        d1m = workspace.load(f1)
        assert d1m.repair_folder == manual and d1m.repair_folder_source == 'manual'
        import shutil
        shutil.rmtree(manual)                                                # 個別資料夾不見了 → 改用自動對應
        assert workspace.load(f1).repair_folder == root / '斗六' / '三和橋'
    finally:
        workspace.set_repair_root('')
    assert workspace.load(f3).cad_export_dir() == f3 / folders.BASIC / 'cad_export'


def test_v380_repair_root_per_sheet(tmp_path):
    """v3.80：維修資料夾根目錄可依工作表分別指定；未指定或資料夾不存在時用預設根目錄。"""
    from bridgerepair.core import folders, workspace

    default, own = tmp_path / '預設', tmp_path / '北港成果'
    for r in (default, own):
        (r / '過港橋').mkdir(parents=True)

    def bridge(book, sheet, name='過港橋'):
        f = folders.ensure(tmp_path / 'work' / book / sheet / name)
        workspace.save_meta(f, name=name, book=book, sheet=sheet)
        return f

    north, south = bridge('115年', '北港'), bridge('115年', '斗六')
    other_year, new = bridge('116年', '北港'), bridge('115年', '北港', '新橋')
    key = workspace.sheet_root_key('115年', '北港')
    try:
        workspace.set_repair_root(str(default), {key: str(own)})
        assert workspace.load(north).repair_folder == own / '過港橋'
        assert workspace.load(south).repair_folder == default / '過港橋'
        assert workspace.load(other_year).repair_folder == default / '過港橋'      # 不同總表的同名工作表不受影響
        assert workspace.load(new).cad_export_dir() == own / '新橋' / 'cad_export'
        workspace.set_repair_root('', {key: str(own)})                             # 只設工作表、沒有預設
        assert workspace.load(north).repair_folder == own / '過港橋'
        assert workspace.load(south).repair_folder is None
        workspace.set_repair_root(str(default), {key: str(tmp_path / '不存在')})
        assert workspace.load(north).repair_folder == default / '過港橋'
    finally:
        workspace.set_repair_root('')


def _span_scan(items, date='2026-01-30'):
    """items：[(構件, 欄位, 備註, U)] → 掃描檔。"""
    from repair.samples import defect, row
    rows = [row(c, c + '/'.join(cols.values()), [defect(f'{date}{i}', '混凝土剝落、破碎、鋼筋外露', remark, u)], '', cols)
            for i, (c, cols, remark, u) in enumerate(items)]
    return {'header': {'檢測日期': date}, 'rows': rows}


def _span_text(groups):
    import re
    from bridgerepair.core.span_defects import render_html
    return [re.sub(r'<[^>]+>', '', p) for p in render_html(groups).split('</p>') if p]


def test_v390_defects_grouped_by_span_component_and_exact_position():
    """v3.90：U≧3／U=2 依橋跨（S1＝A1、S1、P1；S2＝P2、S2；Sn＝Sn、A2）→ 構件 → 樣態列出精確位置。"""
    from bridgerepair.core.span_defects import group_by_span, render_html

    def girder(span, code):
        return '主梁', {'位置': f'S{span:03d}', '編號': code}
    latest = _span_scan([
        ('橋面板', {'編號': 'S003'}, 'S3 混凝土裂縫(0.3mm*2m)', 3),
        (*girder(3, '3G5'), 'S3G5-All 混凝土剝落鋼筋外露 (15處)', 3),
        (*girder(3, '3G1'), 'S3G1-All 混凝土剝落鋼筋外露 (15處)', 3),
        (*girder(3, '3G4'), 'S3G4-All 混凝土剝落鋼筋外露 (15處)', 3),
        (*girder(4, '4G1'), 'S4G1-All 混凝土剝落鋼筋外露 (15處)', 3),
        (*girder(4, '4G3'), 'S4G3-All 混凝土剝落鋼筋外露 (15處)', 2),
        ('墩柱與帽梁', {'位置': '橋墩', '編號': 'P001'}, 'P1-1 混凝土剝落(1m*1m)', 3),
        ('墩柱與帽梁', {'位置': '橋墩', '編號': 'P003'}, 'P3 混凝土剝落(1m*1m)', 3),
        ('引道路堤護欄', {'位置': '橋頭'}, 'A1-1L 破裂 (1m*0.2m)', 2),
        ('橋台', {'位置': '橋尾'}, 'A2-中間 混凝土剝落 (3處)', 2),
        ('其他', {'設施類別': '鋪面'}, '龜裂', 2),
        (*girder(1, '1G1'), 'S1G1 混凝土剝落', 1),
    ])
    groups = group_by_span(None, latest, '4')
    assert _span_text(groups[3]) == [
        '【S1（A1、S1、P1）】', '墩柱與帽梁', '混凝土剝落', 'P1-1',
        '【S3（P3、S3）】', '墩柱與帽梁', '混凝土剝落', 'P3',
        '主梁', '混凝土剝落鋼筋外露', 'S3/3G1、3G4、3G5', '橋面板', '混凝土裂縫', 'S3',
        '【S4（S4、A2）】', '主梁', '混凝土剝落鋼筋外露', 'S4/4G1']
    assert _span_text(groups[2]) == [
        '【S1（A1、S1、P1）】', '引道路堤護欄', '破裂', 'A1-1L',
        '【S4（S4、A2）】', '橋台', '混凝土剝落', 'A2-中間', '主梁', '混凝土剝落鋼筋外露', 'S4/4G3',
        '【未標示橋跨】', '其他（鋪面）', '龜裂', '鋪面']
    # 單跨：A1、S1、A2 都在 S1
    one = group_by_span(None, _span_scan([('橋台', {'位置': '橋尾'}, 'A2 混凝土剝落', 3)]), 1)
    assert one[3][0].title == 'S1（A1、S1、A2）'
    # 與前期比對：前期已有且 U 沒升級＝一般字；U 升級或新增＝粗體
    prior = _span_scan([(*girder(3, '3G1'), 'S3G1-All 混凝土剝落鋼筋外露 (15處)', 3),
                        (*girder(3, '3G4'), 'S3G4-All 混凝土剝落鋼筋外露 (15處)', 2)], '2024-09-30')
    html = render_html(group_by_span(prior, latest, 4)[3])
    assert 'S3/3G1、<b>3G4</b>、<b>3G5</b>' in html
    assert group_by_span(None, None) == {3: [], 2: []}


def test_v390_multi_position_remark_goes_to_each_span():
    from bridgerepair.core.span_defects import group_by_span
    scan = _span_scan([('橋梁排水設施', {}, 'P1~P3 阻塞', 2)])
    assert [g.span for g in group_by_span(None, scan)[2]] == [1, 2, 3]


def test_v440001_pci_plan_gbf_default_and_gtf_for_slab_group():
    """v4.40.001：預力 I 梁仰視平面圖預設／主梁採 GBF（下翼緣寬），橋面板分組出圖自動改採 GTF（上翼緣寬）。"""
    from bridgerepair.core import annotations as A, cad_export, diaphragm as D, section as S, sheet_layout as SL
    from bridgerepair.core import layout_catalog

    ev = {
        'spans': '1', 'length': '25', 'full_width': '9.0', 'net_width': '8.0',
        'girder_type': 'I型梁', 'girder_material': '預力混凝土',
        'girder_count': '4', 'girder_height': '1.5', 'deck': '0.2', 'railing': '0.5',
    }
    sec = S.compute_section_model(ev)
    assert sec.kind == S.KIND_PCI and sec.pci_spec is not None
    # Type II: GTF = 100 cm, GBF = 50 cm
    gbf_m = round(float(sec.pci_spec['GBF']) / 100.0, 3)
    gtf_m = round(float(sec.pci_spec['GTF']) / 100.0, 3)
    assert abs(gbf_m - 0.50) < 1e-6 and abs(gtf_m - 1.00) < 1e-6

    pm_gbf = D.compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[25.0])
    assert pm_gbf.pci_flange_mode == D.PCI_FLANGE_GBF
    assert all(abs(g.width - gbf_m) < 1e-6 for g in pm_gbf.girders)

    pm_gtf = D.compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[25.0], pci_flange=D.PCI_FLANGE_GTF)
    assert pm_gtf.pci_flange_mode == D.PCI_FLANGE_GTF
    assert all(abs(g.width - gtf_m) < 1e-6 for g in pm_gtf.girders)
    # 中心距不變，梁間格位淨寬差值精準等於 GTF - GBF
    assert abs(pm_gbf.girders[0].center_x - pm_gtf.girders[0].center_x) < 1e-6
    mid_bay_gbf = next(b for b in pm_gbf.bays if not b.is_cantilever)
    mid_bay_gtf = next(b for b in pm_gtf.bays if not b.is_cantilever)
    assert abs((mid_bay_gbf.width - mid_bay_gtf.width) - (gtf_m - gbf_m)) < 1e-4

    # 依分組名稱與缺失自動判斷 GBF / GTF
    a_girder = A.DefectAnnotation(id='a1', view=A.VIEW_PLAN, component_code='1G1', target_no='No.1', output_group='主梁')
    a_slab = A.DefectAnnotation(id='a2', view=A.VIEW_PLAN, component_code='1S1-1', target_no='No.2', output_group='橋面板')
    assert D.infer_pci_flange_mode('主梁', [a_girder]) == D.PCI_FLANGE_GBF
    assert D.infer_pci_flange_mode('橋面板', [a_slab]) == D.PCI_FLANGE_GTF
    assert D.infer_pci_flange_mode('', [a_slab]) == D.PCI_FLANGE_GTF
    assert D.infer_pci_flange_mode('', [a_girder, a_slab]) == D.PCI_FLANGE_GBF

    # CAD 依構件分別出圖：主梁圖顯示 GBF=50cm、橋面板圖顯示 GTF=100cm
    lp = layout_catalog.build_default_layout(full_width_m=9.0, span_length_m=25.0, span_count=1)
    cat = {i.key: i for i in layout_catalog.drawing_catalog(1, [], groups=layout_catalog.output_groups_of([a_girder, a_slab]))}
    for k_item, item in cat.items():
        if item.kind == SL.BLOCK_PLAN_LOWER and item.group in ('主梁', '橋面板'):
            layout_catalog.place_drawing(lp, item, 0, context={'full_width_m': 9.0, 'span_length_m': 25.0})
    doc, _ = cad_export.build_preview_dxf_doc(None, '預力測試橋', ev, scale=100, annotations=[a_girder, a_slab], layout_plan=lp)
    dim_txts = [e.dxf.text for e in doc.modelspace().query('TEXT') if e.dxf.layer == 'DIM']
    assert '50' in dim_txts and '100' in dim_txts


def test_v440004_merge_girder_locations_in_callout():
    """v4.40.004：同引線群組內同主梁（2G1、2G2…）多段里程依梁號與起始里程排序並以「、」合併。"""
    from bridgerepair.core.annotations import VIEW_PLAN, DefectAnnotation
    from bridgerepair.core.cad.callout_text import format_group_callout

    grp = [
        DefectAnnotation(id='1', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G1', y=8.5, height=3.0),
        DefectAnnotation(id='2', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G2', y=9.5, height=1.0),
        DefectAnnotation(id='3', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G1', y=15.0, height=0.5),
        DefectAnnotation(id='4', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G2', y=15.0, height=0.5),
        DefectAnnotation(id='5', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G2', y=19.0, height=1.0),
        DefectAnnotation(id='6', view=VIEW_PLAN, span_index=2, target_no='No.1', component_code='2G2', y=4.8, height=0.5),
    ]
    txt = format_group_callout(grp, 9.0)
    assert '維修位置:2G1-8.5~11.5、15~15.5、2G2-4.8~5.3、9.5~10.5、15~15.5、19~20' in txt


def test_v440006_span_distribution_formats():
    """v4.40.006：跨數分配多種寫法 → 各跨實際跨長；製圖區與 DXF 一致，無法判讀時以總長平均。"""
    from bridgerepair.core.cad.sheet import _resolve_span_lengths
    from bridgerepair.core.section import max_span_from_text, parse_span_distribution
    from bridgerepair.ui.overview_section import _parse_span_lengths

    want = [15.0, 15.0, 18.0]
    for text in ('2@15M+1@18M', '2@15+18', '15+15+18', '15M + 15M + 18M', '2＠15＋18', '2*15+1*18', '2x15+18', '2×15、18', '15、15、18',
                 '15,15,18', '15 15 18', '15公尺+15公尺+18公尺', 'S1=15\nS2=15\nS3=18', '第1跨：15、第2跨：15、第3跨：18'):
        assert parse_span_distribution(text, 3) == want, text
        assert _parse_span_lengths(text, '48', '3') == (3, want), text
        assert _resolve_span_lengths(None, {'distribution': text, 'length': '48', 'spans': '3'}) == (3, 15.0, want), text
        assert max_span_from_text(text, '48', '3') == 18.0, text
    assert parse_span_distribution('25+1@42.5+2@40+30') == [25.0, 42.5, 40.0, 40.0, 30.0]
    assert parse_span_distribution('原設計 2@15M（1@18M 為後期擴建）', 3) == want       # 夾雜文字只取明確寫法
    # 單一數字、個數與跨數不符、文字：不猜，維持總長平均
    for text in ('12', '3', '15+18', '詳竣工圖', ''):
        assert parse_span_distribution(text, 3) == [], text
        assert _parse_span_lengths(text, '48', '3') == (3, [16.0] * 3), text
