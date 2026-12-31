"""引線說明的文字：斷行、數量算式、位置合併與內容。"""
from __future__ import annotations

import re

from .. import std_numbers
from ..annotations import (
    callout_group_key, DefectAnnotation, PLAN_VIEWS, round_volume, squash, trim_location, UNIT_BRIDGE, UNIT_EACH,
    UNIT_M, UNIT_M3, VIEW_PIER, VIEW_PIER_BACK, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
)
from ..sheet_layout import _char_w, mtext_height
from .primitives import _fmt_m, _NO_LINE_START
from .tweaks import BrokenText

_VIEW_FALLBACK = {
    VIEW_PLAN: '橋面板／主梁(下構)',
    VIEW_PLAN_UPPER: '橋面／護欄(上構)',
    VIEW_PIER: '橋墩',
    VIEW_PIER_BACK: '橋墩',
    'pier_left': '橋墩側面',
    'pier_right': '橋墩側面',
    VIEW_SIDE_LEFT: '左側立面(上／下構)',
    VIEW_SIDE_RIGHT: '右側立面(上／下構)',
}
_FORMULA_BREAK_RE = re.compile(r'(?<=[+=；])')
_QTY_LINE_RE = re.compile(r'^\s*[AVL]=')


def wrap_formula_lines(text: str, max_w: float, measure) -> str:
    """數量算式（A=…+…=總和）等無空白的長算式於 + ／ = ／ ； 後斷行，讓合併多筆時的總和不被截斷或蓋住。

    measure(str)->寬度（與 max_w 同單位）；只處理含 + 或 = 且超出寬度的行，中文說明行照常由排版自動換行。
    """
    if max_w <= 0 or not text:
        return text
    out: list[str] = []
    for line in str(text).split('\n'):
        # 只處理數量算式行（A=／V=／L=…）；維修位置（X=…, Y=…）等說明行交由排版在空白／逗號處換行，避免斷成「Y=↵4.00m」
        if not _QTY_LINE_RE.match(line) or measure(line) <= max_w:
            out.append(line)
            continue
        cur = ''
        for tok in (s for s in _FORMULA_BREAK_RE.split(line) if s):
            if cur and measure(cur + tok) > max_w:
                out.append(cur)
                cur = tok
            else:
                cur += tok
        if cur:
            out.append(cur)
    return '\n'.join(out)


_BREAK_AFTER = set('、，,；;：:）)]」+=*/ ')
_BREAK_BEFORE = set('（([「')


def wrap_text_lines(text: str, max_w: float, measure) -> list[str]:
    """逐行依實際字寬斷行（不依賴 Qt 自動換行：Windows 中文字串常不在字間斷行而被截掉）。

    優先在 、，；：）+ = * 等符號後或中文字間斷開；英數連續字串（例 1S2-2、3.00m）盡量不拆開。
    """
    out: list[str] = []
    if max_w <= 0:
        return str(text).split('\n')
    for line in str(text).split('\n'):
        while line and measure(line) > max_w:
            cut = 0
            for i in range(1, len(line) + 1):
                if measure(line[:i]) > max_w:
                    break
                cut = i
            cut = max(1, cut)
            best = 0
            for j in range(cut, 0, -1):
                a, b = line[j - 1], line[j] if j < len(line) else ''
                if b and b in _NO_LINE_START and j > 1:         # 標點不落在行首，改把前一字一起移到下一行
                    continue
                if a in _BREAK_AFTER or b in _BREAK_BEFORE or ord(a) > 0x2E80 or (b and ord(b) > 0x2E80):
                    best = j
                    break
            if best < max(1, cut // 3):
                best = cut
            out.append(line[:best].rstrip())
            line = line[best:].lstrip()
        out.append(line)
    return out


def wrap_callout_for_cad(text: str, char_h: float, width: float) -> str:
    """CAD MTEXT 用：依字寬先斷好行（無空白的長算式 CAD 不會自動換行；中文長行先斷好，排版預覽與 CAD 才會一致）。"""
    def measure(s: str) -> float:
        return sum(_char_w(c) for c in s) * char_h
    if isinstance(text, BrokenText):        # 排版頁斷好的行照用，只有內容改過的欄位重新斷行
        return BrokenText('\n'.join(
            '\n'.join(wrap_text_lines(wrap_formula_lines(ln, width, measure), width, measure)) if i in text.loose else ln
            for i, ln in enumerate(text.split('\n'))))
    return '\n'.join(wrap_text_lines(wrap_formula_lines(text, width, measure), width, measure))


def _callout_height(text: str, char_h: float, width: float) -> float:
    return mtext_height(wrap_callout_for_cad(text, char_h, width), char_h, 1e9 if isinstance(text, BrokenText) else width)


def _body_width(body: str, th: float, tw: float, k: float) -> float:
    w = max(sum(_char_w(c) for c in ln) * th for ln in body.split('\n')) + 0.2 * k
    return w if isinstance(body, BrokenText) else min(tw, w)


def _ann_key(ann: DefectAnnotation) -> str:
    return callout_group_key(ann)


def group_quantity_formula(group: list[DefectAnnotation], *, single_fixed: bool = False) -> str:
    """同一編號／引線群組多處缺失的數量算式（依個人標註習慣：A=0.5m*0.5m*5=1.25m²、A=(0.5m+0.25m*2)*10m*2=10.00m²）。"""
    # 若手動合併含不同計價單位（例面積＋長度），各別計算後以「；」連接
    units = list(dict.fromkeys(a.unit for a in group))
    if len(units) > 1:
        parts = [group_quantity_formula([a for a in group if a.unit == u], single_fixed=single_fixed) for u in units]
        return '；'.join(parts)
    unit = group[0].unit
    fm = (lambda v: f'{v:.2f}m') if single_fixed else _fmt_m
    if unit == UNIT_EACH:
        return f'數量:{len(group)}處'
    if unit == UNIT_BRIDGE:
        return f'數量:{len(group)}座'
    if unit == UNIT_M:
        lens: dict[str, int] = {}
        for a in group:
            key = fm(a.quantity)
            lens[key] = lens.get(key, 0) + 1
        terms = [f'{l}*{n}' if n > 1 else l for l, n in lens.items()]
        total = sum(a.quantity for a in group)
        if len(group) == 1:
            return f'L={total:.2f}m'
        return f'L={"+".join(terms)}={total:.2f}m'
    if unit == UNIT_M3:
        return _volume_formula(group, fm)
    area = _area_formula(group, fm)
    # 面積計價但有填修補深度：另附體積算式（例 A=0.5m*0.5m=0.25m²；V=0.5m*0.5m*0.05m=0.013m³）
    if any(a.depth_m > 0 for a in group):
        return f'{area}；{_volume_formula([a for a in group if a.depth_m > 0], fm)}'
    return area


def _has_top_level_plus(expr: str) -> bool:
    """算式是否含括號外的 +（需加括號才能再相乘，例 0.4m*13.5m+1m*2*14.7m）。"""
    depth = 0
    for ch in expr:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == '+' and depth == 0:
            return True
    return False


def _size_term(a: DefectAnnotation, fm, *, alone: bool = False) -> str:
    """單處修補框尺寸算式：寬（含平面圖 90° 轉折側面）*長；點選構件帶入者用構件算式（梯形、主梁扣 B2）。"""
    if a.shape_valid and a.area_formula:
        # 單獨一項時不加括號（例 A=0.4m*13.5m+1m*2*14.7m=34.80m²）；與其他項相乘／計數時才加
        needs = _has_top_level_plus(a.area_formula) and not alone
        return f'({a.area_formula})' if needs else a.area_formula
    wl, wr = (a.wrap_left_m, a.wrap_right_m) if a.view in PLAN_VIEWS else (0.0, 0.0)
    base = a.height if a.is_diaphragm else a.width        # 橫隔梁：底寬＋正面＋背面（沿橋長方向）
    if wl > 0 or wr > 0:
        if abs(wl - wr) < 1e-6:
            w = f'({fm(base)}+{fm(wl)}*2)'
        else:
            w = '(' + '+'.join([fm(base)] + [fm(v) for v in (wl, wr) if v > 0]) + ')'
    else:
        w = fm(base)
    return f'{fm(a.width)}*{w}' if a.is_diaphragm else f'{w}*{fm(a.height)}'


def _counted_terms(keys: list[str]) -> str:
    counts: dict[str, int] = {}
    for k in keys:
        counts[k] = counts.get(k, 0) + 1
    return '+'.join(f'{k}*{n}' if n > 1 else k for k, n in counts.items())


def _area_formula(group: list[DefectAnnotation], fm) -> str:
    total = sum(a.area_m2 for a in group)
    return f'A={_counted_terms([_size_term(a, fm, alone=len(group) == 1) for a in group])}={total:.2f}m²'


def _depth_m(v: float) -> str:
    """深度顯示：去尾零（0.05m、0.125m）。"""
    return f'{float(v):.3f}'.rstrip('0').rstrip('.') + 'm'


def _volume_formula(group: list[DefectAnnotation], fm) -> str:
    total = sum(a.volume_raw for a in group)
    terms = _counted_terms([f'{_size_term(a, fm)}*{_depth_m(a.depth_m)}' for a in group])
    return f'V={terms}={round_volume(total):.2f}m³'


def _merge_girder_locations(locs: list[str]) -> list[str]:
    """將同主梁（如 2G1、2G2…）的多段里程位置合併，依梁號與起始里程排序並以「、」分隔數字。

    例：['2G1-8.5~11.5', '2G2-9.5~10.5', '2G1-15~15.5', '2G2-4.8~5.3']
      → ['2G1-8.5~11.5、15~15.5', '2G2-4.8~5.3、9.5~10.5']
    """
    girder_groups: dict[str, list[str]] = {}
    others: list[str] = []
    for raw in locs:
        s = str(raw or '').strip()
        if not s:
            continue
        m = re.match(r'^(\d+)[Gg](\d+)-(.+)$', s)
        if m:
            prefix = f'{int(m.group(1))}G{int(m.group(2))}'
            rng = m.group(3).strip()
            lst = girder_groups.setdefault(prefix, [])
            if rng and rng not in lst:
                lst.append(rng)
        elif s not in others:
            others.append(s)

    def _girder_key(prefix: str) -> tuple[int, int]:
        m = re.match(r'^(\d+)G(\d+)$', prefix)
        return (int(m.group(1)), int(m.group(2))) if m else (999, 999)

    def _range_key(rng: str) -> tuple[float, str]:
        m = re.search(r'-?\d+(?:\.\d+)?', rng)
        return (float(m.group(0)) if m else 1e9, rng)

    merged: list[str] = []
    for prefix in sorted(girder_groups, key=_girder_key):
        ranges = sorted(girder_groups[prefix], key=_range_key)
        merged.append(f'{prefix}-{"、".join(ranges)}')
    merged.extend(others)
    return merged


def auto_location_text(group: list[DefectAnnotation], ref_width_m: float) -> str:
    """依標註位置自動產生的維修位置；主梁寫成 1G1-3~5（單側面 1G1-3L~5L），同主梁多段合併（2G1-8.5~11.5、15~15.5）。"""
    return '、'.join(_merge_girder_locations(
        list(dict.fromkeys((a.location_code(ref_width_m) or a.component_code) for a in group if a.component_code))))


def _mentions(text: str, loc: str) -> bool:
    """文字是否已寫到該位置（同主梁合併後只留里程，故只比對里程）。"""
    return bool(re.search(rf'(?<![\d.]){re.escape(squash(loc.split("-", 1)[-1]))}', squash(text)))


def member_locations(group: list[DefectAnnotation], ref_width_m: float) -> list[str]:
    return list(dict.fromkeys(loc for loc in (a.location_code(ref_width_m) or a.component_code for a in group) if loc))


def group_location_text(group: list[DefectAnnotation], ref_width_m: float, *, saved: bool = True) -> str:
    """整則引線的維修位置；沒有構件也沒有自訂文字時為空字串。

    saved：採用備註視窗對整則引線編修過的文字（callout_loc）。只加斷句者在位置變動後改用新的自動文字；改過內容者
    維持使用者的文字，之後才新增或移動的缺失補在後面。群組成員過半已不在（改編號、刪除）時不再採用。
    """
    ids = {a.id for a in group}
    kept = next((a.callout_loc for a in group if a.callout_loc
                 and 2 * len(ids & set(a.callout_loc['ids'])) > len(a.callout_loc['ids'])), None) if saved else None
    if kept:
        text = trim_location(kept['text'])
        if squash(text) != kept['base']:
            return '、'.join([text, *(loc for loc in member_locations(group, ref_width_m)
                                      if loc not in kept['codes'] and not _mentions(text, loc))])
        if squash(group_location_text(group, ref_width_m, saved=False)) == kept['base']:
            return text
    custom = list(dict.fromkeys(a.custom_location for a in group if a.custom_location))
    auto = auto_location_text(group, ref_width_m)
    if custom and any(a.from_side for a in group):       # 併入側視圖標註：自訂文字尚未提到的側面位置補在後面
        for a in group:
            loc = a.location_code() if a.from_side else ''
            if loc and not _mentions(''.join(custom), loc):
                custom.append(loc)
    # 自動文字加斷句：內容仍符合目前位置才沿用，否則改用新的自動文字
    broken = next((trim_location(a.location_text) for a in group if a.location_auto and a.location_auto == squash(auto)
                   and not a.custom_location), '')
    lead = '\n' if any(a.custom_location_raw.startswith('\n') for a in group) else ''
    return lead + '、'.join(custom) if custom else broken or auto


def format_group_callout(group: list[DefectAnnotation], ref_width_m: float) -> str:
    """引線說明文字：No.x／維修位置／劣化類型／維修工法／數量算式（同引線群組或同編號合併一則）。

    位置已由圖上的連續尺寸標出，維修位置只寫構件（或備註視窗自訂的維修位置）；未填時才以圖面名稱＋座標表示。
    """
    first = group[0]
    # 各欄逐一組成（維修位置等自訂文字可含「斷句」換行，不能用固定行號取代，否則多出的行會重複殘留）
    # 合併引線保留各自編號時，標題顯示「No.1、No.2」；同編號則顯示「No.1」
    nos = list(dict.fromkeys(a.target_no.strip() or a.id for a in group))
    loc = group_location_text(group, ref_width_m)
    if loc:
        loc_line = f'維修位置:{loc}'
    else:
        pos = '、'.join(dict.fromkeys(a.position_tag(ref_width_m) for a in group))
        loc_line = f'維修位置:{_VIEW_FALLBACK.get(first.view, "主梁／上構")}（{pos}）'
    det_custom = next((a.deterioration.strip() for a in group if a.deterioration.strip()), '')
    meth_custom = next((a.method.strip() for a in group if a.method.strip()), '')
    def_det, def_meth = first.texts()
    lines = ['、'.join(nos), loc_line, f'劣化類型:{det_custom or def_det}', f'維修工法:{meth_custom or def_meth}',
             group_quantity_formula(group)]
    notes = list(dict.fromkeys(a.note for a in group if a.note))
    if notes:
        lines.append('備註:' + '；'.join(notes))
    return std_numbers.current().text('\n'.join(lines))


def format_rebar_callout_mtext(ann: DefectAnnotation, ref_width_m: float) -> str:
    """依 S-1~S-6(斗六).dxf 標準格式產出缺失引線說明文字（單筆；說明區明細用）。"""
    no = ann.target_no or ann.id
    if ann.location_text.strip():
        loc_line = f'維修位置:{trim_location(ann.location_text)}'
    else:
        loc = ann.component_code or _VIEW_FALLBACK.get(ann.view, '主梁／上構')
        loc_line = f'維修位置:{loc}（{ann.position_tag(ref_width_m)}）'
    det, meth = ann.texts()
    lines = [no, loc_line, f'劣化類型:{det}', f'維修工法:{meth}', group_quantity_formula([ann], single_fixed=True)]
    if ann.note:
        lines.append(f'備註:{ann.note}')
    return std_numbers.current().text('\n'.join(lines))
