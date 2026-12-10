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
    rows = compare.build(prior, latest, index['by_der'])
    kinds = {(r.component, r.prior is not None, r.latest is not None) for r in rows}
    assert any(p and l for _c, p, l in kinds)            # 主梁前後期配對
    assert any(l and not p for _c, p, l in kinds)        # 護欄新增
    page = compare.render_html(rows, '四湖N40', '2023-05-01', '2025-06-09')
    assert 'file://' in page and '尚未下載' in page and '護欄' in page
    assert '護欄' not in compare.render_html(rows, 'x', '', '', min_u=3).split('</h3>')[1]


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
    cad_path = workspace.save_cad(data, '北港/14.椬梧橋')
    cad = json.loads(cad_path.read_text(encoding='utf-8'))
    assert cad['superstructure'] == '板橋'                 # RC版梁
    assert cad['dimensions']['full_width'] == '7.3' and cad['spans'][0]['girders'] == ['S1G1', 'S1G2']
    assert [t['no'] for t in cad['repair_targets']] == ['No.1', 'No.2'] and cad['repair_targets'][0]['u'] == 3
    newer = dict(latest, header=dict(latest['header'], 檢測日期='2026-01-01'))
    workspace.save_scan(folder, '最新期', newer)
    assert workspace.load(folder).latest_date() == '2026-01-01'
    assert (folder / '02.brigdedata' / '舊-最新期_2025-06-09.json').is_file()
