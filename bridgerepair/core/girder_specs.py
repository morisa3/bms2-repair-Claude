"""標準梁規格：H 型鋼、鋼箱、混凝土箱型梁與 PCI 梁尺寸表。"""
from __future__ import annotations

import re

# 表 4 各類型 PCI 型梁標準尺寸表（跨徑為 m；其餘尺寸單位皆為 cm）
PCI_TYPES: dict[str, dict[str, float]] = {
    'Type I':   {'span_m': 20, 'GTF': 42,  'GBF': 56, 'GHT': 115, 'TFT': 18, 'BFT': 18, 'GWB': 20,
                 'H1': 12, 'H2': 0, 'H3': 19, 'F1': 0, 'F2': 18.0, 'GBL': 130, 'GBH': 100},
    'Type II':  {'span_m': 25, 'GTF': 100, 'GBF': 50, 'GHT': 150, 'TFT': 15, 'BFT': 20, 'GWB': 20,
                 'H1': 12, 'H2': 0, 'H3': 12, 'F1': 0, 'F2': 15.0, 'GBL': 115, 'GBH': 100},
    'Type III': {'span_m': 30, 'GTF': 100, 'GBF': 55, 'GHT': 170, 'TFT': 15, 'BFT': 24, 'GWB': 20,
                 'H1': 15, 'H2': 0, 'H3': 21, 'F1': 0, 'F2': 17.5, 'GBL': 130, 'GBH': 200},
    'Type IV':  {'span_m': 35, 'GTF': 110, 'GBF': 67, 'GHT': 200, 'TFT': 15, 'BFT': 24, 'GWB': 20,
                 'H1': 15, 'H2': 0, 'H3': 21, 'F1': 0, 'F2': 23.5, 'GBL': 150, 'GBH': 200},
    'Type V':   {'span_m': 40, 'GTF': 120, 'GBF': 70, 'GHT': 200, 'TFT': 15, 'BFT': 25, 'GWB': 20,
                 'H1': 15, 'H2': 0, 'H3': 35, 'F1': 0, 'F2': 25.0, 'GBL': 150, 'GBH': 200},
    'Type VI':  {'span_m': 45, 'GTF': 130, 'GBF': 70, 'GHT': 220, 'TFT': 18, 'BFT': 33, 'GWB': 20,
                 'H1': 15, 'H2': 0, 'H3': 25, 'F1': 0, 'F2': 25.0, 'GBL': 165, 'GBH': 200},
    'Type VII': {'span_m': 45, 'GTF': 140, 'GBF': 70, 'GHT': 220, 'TFT': 20, 'BFT': 35, 'GWB': 20,
                 'H1': 15, 'H2': 0, 'H3': 25, 'F1': 0, 'F2': 25.0, 'GBL': 165, 'GBH': 200},
}
PCI_DIM_KEYS: tuple[str, ...] = ('GHT', 'GTF', 'GBF', 'GWB', 'TFT', 'BFT', 'H1', 'H2', 'H3', 'F1', 'F2', 'GBL', 'GBH')
# CNS / 錦德鋼鐵標準 H 型鋼公稱尺寸表（單位 mm：(H, B, t1腹板厚, t2翼緣厚, r圓角)）
H_BEAM_SPECS: tuple[tuple[int, int, float, float, float], ...] = (
    (100, 100, 6.0, 8.0, 8.0),
    (125, 125, 6.5, 9.0, 8.0),
    (150, 75, 5.0, 7.0, 8.0),
    (150, 150, 7.0, 10.0, 8.0),
    (175, 90, 5.0, 8.0, 8.0),
    (175, 175, 7.5, 11.0, 13.0),
    (200, 100, 5.5, 8.0, 8.0),
    (200, 200, 8.0, 12.0, 13.0),
    (250, 125, 6.0, 9.0, 8.0),
    (250, 250, 9.0, 14.0, 16.0),
    (300, 150, 6.5, 9.0, 13.0),
    (300, 300, 10.0, 15.0, 18.0),
    (350, 175, 7.0, 11.0, 13.0),
    (350, 350, 12.0, 19.0, 20.0),
    (400, 200, 8.0, 13.0, 16.0),
    (400, 400, 13.0, 21.0, 22.0),
    (450, 200, 9.0, 14.0, 18.0),
    (500, 200, 10.0, 16.0, 18.0),
    (600, 200, 11.0, 17.0, 22.0),
    (600, 300, 12.0, 20.0, 22.0),
    (700, 300, 13.0, 24.0, 28.0),
    (800, 300, 14.0, 26.0, 28.0),
    (900, 300, 16.0, 28.0, 28.0),
)


def match_h_beam_spec(height_m: float, width_m: float = 0.0, manual_text: str = '') -> dict:
    """依梁高 (m) 對照 CNS／錦德型鋼公稱尺寸表回傳 H×B×t1×t2×r (mm)；
    若輸入梁高不在公稱表內，依相鄰公稱尺寸線性內插／比例推算合理值，並支援手動覆寫。
    """
    h_mm = max(100.0, round(float(height_m or 0.50) * 1000.0, 1))
    b_hint = round(float(width_m or 0.0) * 1000.0, 1)
    exact = [row for row in H_BEAM_SPECS if abs(row[0] - h_mm) <= 5.0]
    if exact:
        best = min(exact, key=lambda r: abs(r[1] - b_hint)) if b_hint > 10 else exact[0]
        spec = {
            'nominal': True,
            'H': float(best[0]), 'B': float(best[1]),
            't1': float(best[2]), 't2': float(best[3]), 'r': float(best[4]),
            'label': f'H{best[0]}×{best[1]}×{fmt_num(best[2], 1)}×{fmt_num(best[3], 1)}',
        }
    else:
        by_h: list[tuple[int, int, float, float, float]] = []
        seen_h: set[int] = set()
        for row in H_BEAM_SPECS:
            if row[0] not in seen_h:
                seen_h.add(row[0])
                by_h.append(row)
        by_h.sort(key=lambda r: r[0])
        if h_mm <= by_h[0][0]:
            r0 = by_h[0]
            est_b, est_t1, est_t2, est_r = float(r0[1]), float(r0[2]), float(r0[3]), float(r0[4])
        elif h_mm >= by_h[-1][0]:
            r_last = by_h[-1]
            ratio = h_mm / float(r_last[0])
            est_b = round(min(600.0, max(300.0, r_last[1] * (ratio ** 0.5))) / 10.0) * 10.0
            est_t1 = round(min(32.0, r_last[2] * (ratio ** 0.7)), 1)
            est_t2 = round(min(50.0, r_last[3] * (ratio ** 0.7)), 1)
            est_r = float(r_last[4])
        else:
            lo = max((r for r in by_h if r[0] < h_mm), key=lambda r: r[0])
            hi = min((r for r in by_h if r[0] > h_mm), key=lambda r: r[0])
            f = (h_mm - lo[0]) / max(1.0, float(hi[0] - lo[0]))
            est_b = round((lo[1] + (hi[1] - lo[1]) * f) / 5.0) * 5.0
            est_t1 = round(lo[2] + (hi[2] - lo[2]) * f, 1)
            est_t2 = round(lo[3] + (hi[3] - lo[3]) * f, 1)
            est_r = round(lo[4] + (hi[4] - lo[4]) * f, 1)
        if b_hint > 10:
            est_b = b_hint
        spec = {
            'nominal': False,
            'H': h_mm, 'B': float(est_b),
            't1': float(est_t1), 't2': float(est_t2), 'r': float(est_r),
            'label': f'推估 H{fmt_num(h_mm, 0)}×{fmt_num(est_b, 0)}×{fmt_num(est_t1, 1)}×{fmt_num(est_t2, 1)}',
        }
    if manual_text:
        for k_ in ('H', 'B', 't1', 't2', 'r'):
            m_ = re.search(rf'\b{k_}\s*[=:]\s*(\d+(?:\.\d+)?)', manual_text, re.I)
            if m_:
                spec[k_] = float(m_.group(1))
        tag = 'H' if spec['nominal'] else '自訂 H'
        spec['label'] = f"{tag}{fmt_num(spec['H'], 0)}×{fmt_num(spec['B'], 0)}×{fmt_num(spec['t1'], 1)}×{fmt_num(spec['t2'], 1)}"
    return spec


def match_steel_box_spec(height_m: float, width_m: float = 0.0, manual_text: str = '') -> dict:
    """鋼結構箱型梁尺寸參數（H×B×t，mm）：厚度 t 預設採用同梁高 H 型鋼之 t2（翼緣厚），支援手動覆寫。"""
    hb = match_h_beam_spec(height_m, width_m)
    h_mm = max(150.0, round(float(height_m or 0.80) * 1000.0, 1))
    b_mm = round(float(width_m or 0.0) * 1000.0, 1) if (width_m and width_m > 0.05) else round(max(300.0, min(h_mm, 1200.0)), 1)
    t_mm = float(hb['t2'])
    spec = {
        'nominal': bool(hb['nominal']),
        'H': h_mm, 'B': b_mm, 't': t_mm, 't1': t_mm, 't2': t_mm,
        'label': f"BOX {fmt_num(h_mm, 0)}×{fmt_num(b_mm, 0)}×t{fmt_num(t_mm, 1)}",
    }
    if manual_text:
        for k_ in ('H', 'B', 't'):
            m_ = re.search(rf'\b{k_}\s*[=:]\s*(\d+(?:\.\d+)?)', manual_text, re.I)
            if m_:
                spec[k_] = float(m_.group(1))
        spec['t1'] = spec['t2'] = spec['t']
        spec['label'] = f"BOX {fmt_num(spec['H'], 0)}×{fmt_num(spec['B'], 0)}×t{fmt_num(spec['t'], 1)}"
    return spec


def default_concrete_box_spec(
    height_m: float, full_width_m: float, cant_w_m: float = 0.0, deck_t_m: float = 0.25,
) -> dict:
    """混凝土箱型梁基本參數推估（對照 p03-1 標準單室梯形腹板箱型梁）。"""
    h = max(1.0, float(height_m or 2.2))
    fw = max(4.0, float(full_width_m or 10.0))
    top_t = max(0.20, float(deck_t_m or 0.25))
    bot_t = round(max(0.20, min(0.35, h * 0.10)), 2)
    web_t = round(max(0.30, min(0.50, h * 0.16)), 2)
    cant_w = float(cant_w_m) if (cant_w_m and cant_w_m > 0.2) else round(max(1.0, min(3.0, fw * 0.22)), 2)
    web_slope = 0.25  # 1:4 傾斜腹板
    top_box_w = max(2.0, fw - 2.0 * cant_w)
    bot_w = max(1.4, round(top_box_w - 2.0 * h * web_slope, 2))
    return {
        'H': round(h, 2), 'full_w': round(fw, 2),
        'top_t': round(top_t, 2), 'bot_t': bot_t, 'web_t': web_t,
        'cant_w': round(cant_w, 2), 'top_box_w': round(top_box_w, 2),
        'bot_w': bot_w, 'web_slope': web_slope,
    }


def fmt_num(value: float | None, decimals: int = 2) -> str:
    """格式化浮點數：去掉小數點後尾端多餘 0（例：1.50 -> '1.5'，20.0 (decimals=0) -> '20'，0.0 -> '0'）。"""
    if value is None:
        return ''
    rounded = round(float(value), decimals)
    if abs(rounded) < 1e-9:
        return '0'
    if decimals <= 0:
        return str(int(round(rounded)))
    text = f'{rounded:.{decimals}f}'
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def match_pci_type_by_span(span_m: float | None, *, spacing_cm: float | None = None) -> str:
    """依橋梁跨徑（m）對應表 4 之 PCI 型式（Type I ~ Type VII）。
    20m→Type I、25m→Type II、30m→Type III、35m→Type IV、40m→Type V、45m→Type VI（大間距重載可選 Type VII）。
    """
    if span_m is None or span_m <= 22.5:
        return 'Type I'
    if span_m <= 27.5:
        return 'Type II'
    if span_m <= 32.5:
        return 'Type III'
    if span_m <= 37.5:
        return 'Type IV'
    if span_m <= 42.5:
        return 'Type V'
    if spacing_cm is not None and spacing_cm >= 255:
        return 'Type VII'
    return 'Type VI'


def build_pci_spec(
    span_m: float | None,
    girder_height_m: float | None = None,
    *,
    preferred_type: str | None = None,
    spacing_cm: float | None = None,
) -> dict[str, float | str]:
    """依跨徑（或指定型式）建立 PCI 尺寸字典（cm）；若使用者已輸入大梁高度(m)，以輸入高度覆寫 GHT。"""
    ptype = preferred_type if preferred_type in PCI_TYPES else match_pci_type_by_span(span_m, spacing_cm=spacing_cm)
    spec: dict[str, float | str] = {'type': ptype}
    spec.update(PCI_TYPES[ptype])
    if girder_height_m is not None and girder_height_m > 0:
        spec['GHT'] = round(float(girder_height_m) * 100.0, 1)
    if span_m is not None and span_m > 0:
        spec['bridge_span_m'] = round(float(span_m), 2)
    return spec


def format_pci_dimensions(spec: dict[str, float | str]) -> str:
    """將 PCI 尺寸字典轉成寫入總表「預力I梁尺寸資料」的清晰字串（單位 cm）。"""
    ptype = str(spec.get('type') or 'Type I')
    span = spec.get('span_m')
    head = f'{ptype}(跨徑{fmt_num(span, 1)}m)' if span else ptype
    parts = [f'{k}={fmt_num(spec.get(k), 1)}' for k in PCI_DIM_KEYS if spec.get(k) is not None]
    return f'{head}｜' + ', '.join(parts) + ' (cm)'


def parse_pci_dimensions(text: str) -> dict[str, float | str] | None:
    """從「預力I梁尺寸資料」文字還原 PCI 尺寸字典；無法解析回傳 None。"""
    raw = str(text or '').strip()
    if not raw:
        return None
    spec: dict[str, float | str] = {}
    m_type = re.search(r'Type\s*(VII|VI|IV|V|III|II|I)\b', raw, re.I)
    if m_type:
        norm_roman = m_type.group(1).upper()
        ptype = f'Type {norm_roman}'
        if ptype in PCI_TYPES:
            spec['type'] = ptype
            spec.update(PCI_TYPES[ptype])
    for key in PCI_DIM_KEYS:
        m = re.search(rf'\b{key}\s*[=:]\s*(\d+(?:\.\d+)?)', raw, re.I)
        if m:
            spec[key] = float(m.group(1))
    if not any(k in spec for k in ('GTF', 'GBF', 'GHT')):
        return None
    spec.setdefault('type', 'Type I')
    return spec
