"""維修設計助手測試用的假資料（掃描檔、基本資料、捷徑檔）。"""
import struct

from openpyxl import Workbook



def defect(der_id, deterioration, remark, u, d_location='', photos=(), repaired=False):
    return {'deru': f'31{1}{u}', 'status': '缺失', 'deterioration': deterioration, 'method_id': f'M{der_id}',
            'der_id': str(der_id), 'repaired': repaired, 'options': {}, 'photos': list(photos),
            'fields': {'remark': remark, 'd_location': d_location, 'u': str(u), 'd': '3', 'e': '1',
                       'deterioration': deterioration, 'amount': '2', 'unit': '平方公尺', 'method': '混凝土修補'}}


def row(component, cid, defects, label='', columns=None, inspect_id='900'):
    return {'component': component, 'label': label, 'deru': '', 'status': '缺失', 'repair': '', 'expected': len(defects),
            'columns': columns or {}, 'detail_url': '', 'check': '', 'ok': True,
            'keys': {'component_form': component, 'component_id': cid, 'inspect_id': inspect_id, 'inventory_id': '31132'},
            'defects': defects}


def scans():
    base = 'https://bms2.iot.gov.tw/bms3/upload/'
    prior = {'header': {'檢測日期': '2023-05-01', '橋梁名稱': '四湖N40', '檢測員意見': '梁下淨高：H=2.50m'}, 'rows': [
        row('主梁', 'G1', [defect(11, '混凝土剝落鋼筋外露', 'S1G1/混凝土剝落鋼筋外露(1m*0.5m)', 2, 'S1G1',
                                 [base + 'a_take.jpg'])], 'S1G1', {'護欄高度(cm)': '95'}),
        row('橋面板', 'D1', [defect(12, '混凝土裂縫', 'S1/混凝土裂縫(0.3mm*2m)', 2, 'S1')], 'S1', inspect_id='900'),
    ]}
    latest = {'header': {'檢測日期': '2025-06-09', '橋梁名稱': '四湖N40', '檢測員意見': '梁下淨高：H=2.45m'}, 'rows': [
        row('主梁', 'G1', [defect(21, '混凝土剝落鋼筋外露', 'S1G1/混凝土剝落鋼筋外露(1m*0.8m)', 3, 'S1G1',
                                 [base + 'b_take.jpg', base + 'b_mark.jpg'])], 'S1G1', {'護欄高度(cm)': '95'}, '901'),
        row('護欄', 'R1', [defect(22, '混凝土剝落', 'A1-R/護欄混凝土剝落(0.5m*3m)', 2, 'A1-R',
                                 [base + 'c_take.jpg'])], 'A1', inspect_id='901'),
    ]}
    return prior, latest


def basic():
    return {'values': {'route': '雲153', 'road_lv': '縣道', 'spans': '1', 'total_length': '12', 'distribution': '12',
                       'width_min': '6.5', 'width_max': '6.5', 'crossover': '河川',
                       'cad': {'橋梁編號': '19-053', '主梁型式': 'RC版梁', '結構型式': '梁式橋', '橋頭GPS緯度': '23.655379',
                               '橋頭GPS經度': '120.258935', '所在縣市': '雲林縣', '管理機關': '雲林縣政府'}},
            'distribution': ['12'], 'problems': [],
            'structures': [{'extended_id': '1', 'spans': [{'code': 'S1', 'length': '12', 'net_width': '6.5',
                                                            'full_width': '7.3', 'girders': ['S1G1', 'S1G2']}]}],
            'deck': '0.25'}


def lnk_bytes(local_base, suffix='', net_name=''):
    """產生最小的 Windows 捷徑檔（只有 LinkInfo；本機路徑同時寫 ANSI 與 Unicode，ANSI 無法表示的字以 ? 代替）。"""
    flags = 0x2 | 0x80                       # HasLinkInfo | IsUnicode
    header = struct.pack('<I16sII', 0x4C, bytes.fromhex('0114020000000000c000000000000046'), flags, 0x10)
    header += b'\x00' * (0x4C - len(header))
    head_size = 0x24
    vol = struct.pack('<IIII', 0x10, 3, 0, 0x10)
    local = local_base.encode('cp950', errors='replace') + b'\x00'
    net = b''
    if net_name:
        name = net_name.encode('cp950') + b'\x00'
        net = struct.pack('<IIIII', 0x14 + len(name), 0x2, 0x14, 0, 0x20000) + name
    suf = suffix.encode('cp950', errors='replace') + b'\x00'
    vol_off = head_size
    local_off = vol_off + len(vol)
    net_off = local_off + len(local) if net_name else 0
    suffix_off = local_off + len(local) + len(net)
    local_u_off = suffix_off + len(suf)
    local_u = local_base.encode('utf-16-le') + b'\x00\x00'
    suffix_u_off = local_u_off + len(local_u)
    suffix_u = suffix.encode('utf-16-le') + b'\x00\x00'
    body = vol + local + net + suf + local_u + suffix_u
    flags_info = 0x1 | (0x2 if net_name else 0)
    info = struct.pack('<9I', head_size + len(body), head_size, flags_info, vol_off, local_off, net_off, suffix_off,
                       local_u_off, suffix_u_off) + body
    return header + info


HEADS = ['序號', '二代系統ID', '橋梁編號', '橋梁名稱', '橋頭GPS緯度', '橋頭GPS緯度', '道路等級', '路線', '跨數', '橋長',
         '跨數分配', '最小淨寬', '最大淨寬', '全寬', '跨越物體', '主梁型式', '主梁數量', '欄杆高度(m)', '橋面板厚(m)',
         '大梁高度(m)', '橫斷面尺寸表\n(估算)', '前期梁下淨高(m)', '本期梁下淨高(m)', '前期觀測劣化\n(U=2)',
         '前期觀測劣化\n(U≧3)', '本期新增劣化\n(U=2)', '本期新增劣化\n(U≧3)', '過去維修紀錄', '已維修構件狀況',
         '最新檢測日期', '前一期檢測日期']


def make_list(path):
    wb = Workbook()
    ws = wb.active
    ws.title = '北港待維修橋梁總表'
    ws.append(HEADS)
    ws.append([1, None, None, '過港橋'] + [None] * (len(HEADS) - 4))
    ws.append([2, None, None, '四湖N40'] + [None] * 15 + ['0.9', '人工值'] + [None] * 10)
    other = wb.create_sheet('斗六待維修橋梁總表')
    other.append(HEADS)
    other.append([1, None, None, '鹿窟三號橋'] + [None] * (len(HEADS) - 4))
    wb.save(path)
