"""配對用的固定規則（原規則表 excel_config 的預設值；維修助手不讀規則表）：互斥樣態、跨構件對應、只有尺寸的備註。"""
import re

from .data import compact

EXCLUSIVE = (
    ('木本', '草本'),
    ('齒型', '角鋼'),
    ('AC', '混凝土'),
    ('瀝青', '混凝土'),
    ('鋼管', '鋼筋'),
    ('鋼板', '鋼管'),
)

RELATED = (
    (('河道',), ('橋墩基礎', '橋台基礎', '墩柱與帽梁', '橋台', '橋墩／橋基保護設施', '護床工'),
     ('掛淤', '漂流', '淤積', '雜物', '沖刷', '垃圾')),
    (('伸縮縫',), ('橋面板', '主梁', '橫隔梁', '墩柱與帽梁', '橋台'), ('漏水', '白華')),
    (('橋梁排水設施',), ('橋面板', '主梁', '墩柱與帽梁'), ('漏水', '白華', '阻塞')),
    (('引道路堤',), ('引道道路堤保護措施', '引道路堤護欄'), ()),
    (('橋台',), ('橋台基礎', '翼牆／擋土牆'), ()),
    (('墩柱與帽梁',), ('橋墩基礎',), ()),
)

SIZE = re.compile(r'^[\(（]?\s*[\d.]+\s*(?:mm|cm|m|處|個|組|座|支|塊)?\s*(?:[*＊×xX]\s*[\d.]+\s*(?:mm|cm|m|處|個|組|座|支|塊)?\s*)*[\)）]?'
                  r'(?:\s*[*＊×]\s*\d+(?:\.\d+)?)?$')


def exclusive_pairs():
    return EXCLUSIVE


def related_groups():
    return RELATED


def same_deterioration(a, b, component=''):
    """兩筆劣化類型是否相同（混凝土結構裂縫＝混凝土裂縫）。"""
    ca, cb = compact(a), compact(b)
    if not ca or not cb:
        return False
    return ca.replace('混凝土結構裂縫', '混凝土裂縫') == cb.replace('混凝土結構裂縫', '混凝土裂縫')


def split_remark(remark):
    """「A1-上下游 植生 (2處)」→ ('A1-上下游', '植生', ' (2處)')；找不到位置時位置為空。"""
    from .matching import LOCATION_CODE
    text = re.sub(r'[\r\n]+', ' ', str(remark or '')).strip()
    found = re.match(r'^(\S+)\s+(.*)$', text, re.S)
    if found and (LOCATION_CODE.match(found[1]) or re.search(r'[\-－]|整體|上下游|橋頭|橋尾', found[1])):
        location, rest = found[1], found[2]
    else:
        glued = re.match(r'^([A-Za-z]*\d[A-Za-z0-9,，、~～\-_.]*)(?=[\u4e00-\u9fff])', text)   # 「P2、P3掛淤」
        location, rest = (glued[1], text[glued.end():]) if glued else ('', text)
    body = re.match(r'^(.*?)([。(（].*)?$', rest, re.S)
    if body is None:
        return location, rest.strip(), ''
    return location, body[1].strip(), body[2] or ''


def only_size(remark):
    """備註只有尺寸（或位置＋尺寸），沒有劣化敘述：回傳 (位置, 尺寸文字)；否則 None。"""
    text = str(remark or '').strip().rstrip('。')
    if not text:
        return None
    if SIZE.match(text):
        return '', text
    location, description, tail = split_remark(text)
    if location and (not description or SIZE.match(description)) and (tail or description):
        return location, (description + tail).strip()
    return None
