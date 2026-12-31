"""擴建斷面：分段輸入、寬度分配與主梁編號。"""
from __future__ import annotations

import json
import math
import re

from .girder_specs import fmt_num

# 主梁編號起算模式
ORIGIN_LEFT = 'left'       # 由左而右連續編號（G1, G2, ...）
ORIGIN_RIGHT = 'right'     # 由右而左連續編號（最右為 G1，往左遞增）
ORIGIN_CUSTOM = 'custom'   # 各段自訂前綴、起始編號與方向（例：左擴段 擴G1~2、原橋 G1~3）
# 擴建分段尺寸連動鎖定模式
LOCK_SPACING = 'spacing'   # 鎖定梁間距：修改左／右懸臂或梁間距時，自動更新段寬（擴建分組預設）


def to_float(value) -> float | None:
    """文字轉浮點數（去掉單位或空白）；無法解析回傳 None。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    m = re.search(r'-?\d+(?:\.\d+)?', text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def is_solid_slab(girder_type: str) -> bool:
    """是否為實心板梁（實心板／實心版梁；不含具有多支預鑄主梁的空心／版梁）。"""
    t = str(girder_type or '').strip()
    return bool(re.search(r'實心[板版]|solid\s*slab', t, re.I))


def parse_section_group(text: str) -> list[int]:
    """解析「斷面分組」字串（例：'2+3'、'3+2'、'0+3'、'1+3+1'、'2＋3'），回傳各段主梁數。
    少於 2 段或格式不符時回傳空串列（代表單一斷面）。
    """
    raw = str(text or '').strip().replace('＋', '+').replace(' ', '')
    if '+' not in raw:
        return []
    parts = [p for p in raw.split('+') if p != '']
    if len(parts) < 2:
        return []
    counts: list[int] = []
    for p in parts:
        if not p.isdigit():
            return []
        counts.append(int(p))
    return counts


def auto_distribute_segment_widths(
    full_width: float,
    counts: list[int],
    joints: list[float] | None = None,
) -> list[float]:
    """依全寬、各段主梁數與接縫寬度自動分配各段寬度，保證總和精準等於全寬。"""
    n_seg = len(counts)
    if n_seg == 0:
        return []
    j_sum = sum(max(0.0, float(j)) for j in (joints or [])[: max(0, n_seg - 1)])
    avail = max(0.0, full_width - j_sum)
    if avail <= 0:
        return [0.0] * n_seg
    weights = [max(1.5, float(c)) for c in counts]
    w_sum = sum(weights)
    widths: list[float] = []
    used = 0.0
    for idx, wt in enumerate(weights):
        if idx == n_seg - 1:
            widths.append(round(max(0.0, avail - used), 3))
        else:
            val = round(avail * wt / w_sum, 3)
            widths.append(val)
            used += val
    return widths


def auto_distribute_asymmetric_widths(
    seg_width: float,
    girder_count: int,
    girder_width: float,
    *,
    is_left_outer: bool = True,
    is_right_outer: bool = True,
) -> tuple[float, float, float] | None:
    """依段寬、主梁數與大梁寬自動建議 (左懸臂, 右懸臂, 梁與梁間板寬)。
    靠接縫側（非外側）優先配較小內懸臂（約 0.15m 或依比例縮小），靠護欄外側配典型懸臂寬。
    """
    if seg_width <= 0 or girder_count <= 0 or girder_width <= 0:
        return None
    rem = seg_width - girder_count * girder_width
    if rem < -1e-6:
        return None
    rem = max(0.0, rem)
    bays = max(0, girder_count - 1)
    if bays == 0:
        if is_left_outer and not is_right_outer:
            rc = round(min(0.15, rem * 0.2), 3)
            return round(rem - rc, 3), rc, 0.0
        if is_right_outer and not is_left_outer:
            lc = round(min(0.15, rem * 0.2), 3)
            return lc, round(rem - lc, 3), 0.0
        half = round(rem / 2.0, 3)
        return half, round(rem - half, 3), 0.0
    # 內側接縫邊懸臂比例較小（0.15），外側護欄邊比例較大（0.45）
    wl = 0.45 if is_left_outer else 0.12
    wr = 0.45 if is_right_outer else 0.12
    raw_s = rem / (bays + wl + wr)
    s = round(raw_s, 3)
    if bays * s > rem:
        s = math.floor(raw_s * 1000.0 + 1e-9) / 1000.0
    cant_rem = max(0.0, rem - bays * s)
    if wl + wr > 0:
        lc = round(cant_rem * wl / (wl + wr), 3)
        rc = round(max(0.0, cant_rem - lc), 3)
    else:
        lc = rc = 0.0
    return lc, rc, s


def segment_girder_labels(count: int, prefix: str = 'G', start: int = 1, direction: str = 'left') -> list[str]:
    """產生單段由左至右的每支主梁標註名稱（direction='right' 時由右往左遞增）。"""
    if count <= 0:
        return []
    pfx = str(prefix or 'G').strip() or 'G'
    st = max(1, int(start or 1))
    nums = list(range(st, st + count))
    if direction == 'right':
        nums.reverse()
    return [f'{pfx}{n}' for n in nums]


def apply_girder_numbering(spec: dict, origin: str | None = None) -> dict:
    """依起算模式（left / right / custom）更新各段的主梁前綴、起號與方向。"""
    out = dict(spec or {})
    segs = [dict(s) for s in (out.get('segments') or [])]
    mode = origin or str(out.get('girder_origin') or ORIGIN_LEFT)
    if mode not in (ORIGIN_LEFT, ORIGIN_RIGHT, ORIGIN_CUSTOM):
        mode = ORIGIN_LEFT
    out['girder_origin'] = mode
    if mode == ORIGIN_LEFT:
        cursor = 1
        for s in segs:
            cnt = int(round(to_float(s.get('girder_count')) or 0))
            s['label_prefix'] = 'G'
            s['label_start'] = cursor
            s['label_direction'] = 'left'
            cursor += max(0, cnt)
    elif mode == ORIGIN_RIGHT:
        cursor = 1
        for s in reversed(segs):
            cnt = int(round(to_float(s.get('girder_count')) or 0))
            s['label_prefix'] = 'G'
            s['label_start'] = cursor
            s['label_direction'] = 'right'
            cursor += max(0, cnt)
    else:
        # custom：補齊預設值但不覆寫使用者自訂
        cursor = 1
        for s in segs:
            cnt = int(round(to_float(s.get('girder_count')) or 0))
            if not str(s.get('label_prefix') or '').strip():
                s['label_prefix'] = 'G'
            if not s.get('label_start'):
                s['label_start'] = cursor
            if s.get('label_direction') not in ('left', 'right'):
                s['label_direction'] = 'left'
            cursor += max(0, cnt)
    out['segments'] = segs
    return out


def build_default_widened_spec(
    counts: list[int],
    full_width: float,
    base_values: dict | None = None,
    *,
    joint_width: float = 0.05,
    origin: str = ORIGIN_LEFT,
) -> dict:
    """依分組數量（如 [2, 3]、[0, 3]、[1, 3, 1]）建立預設分段擴建規格字典。"""
    base = dict(base_values or {})
    n_seg = len(counts)
    joints = [round(max(0.0, float(joint_width)), 3) for _ in range(max(0, n_seg - 1))]
    widths = auto_distribute_segment_widths(full_width, counts, joints)
    base_gt = str(base.get('girder_type') or '').strip()
    base_gm = str(base.get('girder_material') or '').strip()
    base_deck = str(base.get('deck') or '').strip()
    base_gh = str(base.get('girder_height') or '').strip()
    base_gw = str(base.get('girder_width') or '').strip()
    base_ht = str(base.get('t_haunch_height') or '').strip()
    base_pci = str(base.get('pci_dimensions') or '').strip()

    segs: list[dict] = []
    for idx, cnt in enumerate(counts):
        w = widths[idx] if idx < len(widths) else 0.0
        is_solid = cnt == 0
        gt = '實心板梁' if is_solid else (base_gt if not is_solid_slab(base_gt) else 'T型梁')
        gm = base_gm or ('鋼筋混凝土' if is_solid else '')
        seg_dict = {
            'label': f'段{idx + 1}',
            'width': fmt_num(w, 3) if w > 0 else '',
            'girder_type': gt,
            'girder_material': gm,
            'deck': base_deck,
            'girder_count': str(cnt),
            'girder_height': '0' if is_solid else base_gh,
            'girder_width': '' if is_solid else base_gw,
            'left_cantilever': '',
            'right_cantilever': '',
            'inner_slab_width': '',
            'girder_spacing': '',
            't_haunch_height': '' if is_solid else base_ht,
            'pci_dimensions': '' if is_solid else base_pci,
            'label_prefix': 'G',
            'label_start': 1,
            'label_direction': 'left',
        }
        # 若已知段寬與大梁寬度，預先試算一組合法的左右懸臂與梁間板寬，讓使用者打開立刻看到正確圖形
        gw_f = to_float(seg_dict['girder_width']) or 0.0
        if not is_solid and w > 0 and cnt > 0 and gw_f > 0:
            dist = auto_distribute_asymmetric_widths(
                w, cnt, gw_f,
                is_left_outer=(idx == 0),
                is_right_outer=(idx == n_seg - 1),
            )
            if dist is not None:
                lc, rc, iw = dist
                seg_dict['left_cantilever'] = fmt_num(lc, 3)
                seg_dict['right_cantilever'] = fmt_num(rc, 3)
                seg_dict['inner_slab_width'] = fmt_num(iw, 3)
                seg_dict['girder_spacing'] = fmt_num(gw_f + iw, 3) if cnt > 1 else '0'
        segs.append(seg_dict)

    spec = {'girder_origin': origin, 'lock_mode': LOCK_SPACING, 'joints': joints, 'segments': segs}
    return apply_girder_numbering(spec, origin)


def format_widened_spec(spec: dict | None) -> str:
    """分段擴建規格 → 精簡 JSON 字串（存入 Excel「擴建斷面資料」欄）。"""
    if not spec or not spec.get('segments'):
        return ''
    return json.dumps(spec, ensure_ascii=False, separators=(',', ':'))


def parse_widened_spec(text: str) -> dict | None:
    """解析 Excel「擴建斷面資料」欄的 JSON 字串。"""
    raw = str(text or '').strip()
    if not raw or not raw.startswith('{'):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get('segments'), list) or len(data['segments']) < 2:
        return None
    return data
