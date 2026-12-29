"""橋梁橫斷面幾何、PCI 預力 I 型梁標準尺寸表（公路總局標準圖表 4）與全寬分配檢核（純核心，不依賴 Qt）。

依據《臺灣公路工程 第 38 卷第 4-5 期 — 公路總局預力混凝土簡支梁橋橋梁工程標準圖適用性之探討》
圖 2 與表 4（Type I ~ Type VII，單位 cm；跨徑單位 m）：
- 實心板梁：主梁數量 = 0，大梁高度 = 0。
- I型梁 + 預力混凝土：輸入大梁高度後，依橋梁跨徑自動判讀 Type I~VII 並帶入表 4 其餘細部尺寸（GHT 採用輸入高度）。
- T型梁：手動輸入大梁高度、大梁寬度、梁與梁間距、懸臂板寬、梁與梁間板寬、T梁斜板高（45° 斜率）。
- I型梁 + 鋼結構：手動輸入大梁高度、大梁寬度、梁與梁間距、懸臂板寬、梁與梁間板寬。
- 斷面寬度分配檢核：2 × 懸臂板寬 + N × 大梁寬度 + (N - 1) × 梁與梁間板寬 不得超過全寬。
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import asdict, dataclass, field, replace

from . import open_railing
from .open_railing import OpenRailing

# 主梁編號起算模式
ORIGIN_LEFT = 'left'       # 由左而右連續編號（G1, G2, ...）
ORIGIN_RIGHT = 'right'     # 由右而左連續編號（最右為 G1，往左遞增）
ORIGIN_CUSTOM = 'custom'   # 各段自訂前綴、起始編號與方向（例：左擴段 擴G1~2、原橋 G1~3）

# 擴建分段尺寸連動鎖定模式
LOCK_SPACING = 'spacing'   # 鎖定梁間距：修改左／右懸臂或梁間距時，自動更新段寬（擴建分組預設）
LOCK_WIDTH = 'width'       # 鎖定段寬：修改段寬或左／右懸臂時，自動以剩餘段寬換算梁間距

# 欄杆／護欄型式（9 種工程標準型式，依圖說與現場分類）
RAILING_NJ_A = '紐澤西護欄(Type-A)'                # 紐澤西式護欄 Type-A（外側垂直、底寬 40cm、高≧85cm）
RAILING_NJ_B = '紐澤西護欄(Type-B)'                # 紐澤西式護欄 Type-B（外側懸挑階梯背、底寬 30cm、高≧85cm）
RAILING_NJ_A_PIPE = '紐澤西護欄(Type-A)+單管護欄'   # Type-A 上方加設單管鋼管護欄（140 OD、支柱 310mm）
RAILING_NJ_B_PIPE = '紐澤西護欄(Type-B)+單管護欄'   # Type-B 上方加設單管鋼管護欄（140 OD、支柱 310mm）
RAILING_OPEN_2PIPE = '穿透式雙管護欄'               # 緣石＋支柱(600mm)＋雙管鋼管(140 OD)
RAILING_OPEN_3PIPE = '穿透式三管護欄'               # 基座(50cm)＋支柱(730mm)＋三管鋼管(140φ / 114.3φ×2)
RAILING_OPEN_OLD = '舊式穿透式護欄'                 # 混凝土緣石＋方形混凝土立柱＋兩道方形混凝土橫梁
RAILING_BLOCK_CONTINUOUS = '塊狀護欄(連續式)'       # 實心連續式混凝土牆護欄
RAILING_BLOCK_SPACED = '塊狀護欄(間隔式)'           # 梯形截角塊狀護欄（35cm 底／30cm 頂／長 100cm，預設間隔 0.5m 一處）
DEFAULT_RAILING_SPACING = 0.5                       # 塊狀護欄(間隔式) 預設淨距 (m)

# 舊版三型式別名（向後相容）
RAILING_BLOCK = RAILING_BLOCK_CONTINUOUS
RAILING_NEW_JERSEY = RAILING_NJ_A
RAILING_OPEN = RAILING_OPEN_2PIPE

RAILING_TYPES: tuple[str, ...] = (
    RAILING_NJ_A,
    RAILING_NJ_B,
    RAILING_NJ_A_PIPE,
    RAILING_NJ_B_PIPE,
    RAILING_OPEN_2PIPE,
    RAILING_OPEN_3PIPE,
    RAILING_OPEN_OLD,
    RAILING_BLOCK_CONTINUOUS,
    RAILING_BLOCK_SPACED,
)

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

PCI_TYPE_ORDER: tuple[str, ...] = tuple(PCI_TYPES.keys())
PCI_DIM_KEYS: tuple[str, ...] = ('GHT', 'GTF', 'GBF', 'GWB', 'TFT', 'BFT', 'H1', 'H2', 'H3', 'F1', 'F2', 'GBL', 'GBH')

KIND_SOLID_SLAB = 'solid_slab'
KIND_BOX_CULVERT = 'box_culvert'
KIND_PCI = 'pci'
KIND_T_GIRDER = 't_girder'
KIND_STEEL_I = 'steel_i'
KIND_STEEL_BOX = 'steel_box'
KIND_CONCRETE_BOX = 'concrete_box'
KIND_OTHER = 'other'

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


def normalize_railing_type(text: str | None) -> str:
    """將欄杆／護欄型式正規化為 9 種標準樣式之一（相容舊版三型式與 Type/Tpye 拼寫）。"""
    raw = str(text or '').strip()
    if not raw:
        return RAILING_BLOCK_CONTINUOUS
    low = raw.lower()
    if '紐澤西' in raw or 'new jersey' in low or re.search(r'\bnj\b', low):
        is_b = bool(re.search(r'(?:type|tpye)[\s\-_]*b|b\s*型', low))
        has_pipe = any(k in raw for k in ('單管', '+', '＋', '加高', '鋼管')) or 'pipe' in low
        if has_pipe:
            return RAILING_NJ_B_PIPE if is_b else RAILING_NJ_A_PIPE
        return RAILING_NJ_B if is_b else RAILING_NJ_A
    if any(k in raw for k in ('穿透', '透空', '欄杆', '鋼管', '管式', '鐵管', '鋁', '雙管', '三管')) or 'open' in low:
        if '舊式' in raw or '舊型' in raw or '混凝土' in raw or re.search(r'\brc\b', low):
            return RAILING_OPEN_OLD
        if '三管' in raw or '3管' in low or '3-pipe' in low:
            return RAILING_OPEN_3PIPE
        return RAILING_OPEN_2PIPE
    if any(k in raw for k in ('塊狀', '實心', '牆式', '混凝土')) or 'block' in low:
        if any(k in raw for k in ('間隔', '間斷', '分段')) or 'spaced' in low:
            return RAILING_BLOCK_SPACED
        return RAILING_BLOCK_CONTINUOUS
    return RAILING_BLOCK_CONTINUOUS


NJ_B_STEP_FROM_TOP_M = 0.40   # 紐澤西 TYPE-B 外側凸出折點距護欄（混凝土）頂 40cm（30＋5 截角＋5 外凸）
NJ_PIPE_BARRIER_RATIO = 0.72  # 紐澤西＋鋼管：混凝土護欄占總高比例（與橫斷面繪圖一致）


def side_railing_lines(railing_type: str | None, railing_height_m: float) -> list[float]:
    """側視圖護欄立面需另畫的水平線高度（m，自橋面頂起算）。

    紐澤西 TYPE-B 外側有一段外凸，側視時可見其折線：距護欄頂 0.40m 畫一條水平線；
    TYPE-B＋鋼管以混凝土護欄頂起算。其他型式不加線。
    """
    rt = normalize_railing_type(railing_type)
    h = float(railing_height_m or 0.0)
    if rt == RAILING_NJ_B:
        top = h
    elif rt == RAILING_NJ_B_PIPE:
        top = h * NJ_PIPE_BARRIER_RATIO
    else:
        return []
    y = top - NJ_B_STEP_FROM_TOP_M
    return [round(y, 4)] if y > 0.05 else []


def nj_type_a_top_width(railing_width_m: float) -> float:
    """紐澤西護欄(Type-A) 頂部寬度 (m)：依單側護欄底寬 (全寬 - 淨寬)/2 動態調整。

    依據 Type-A 標準詳圖，臨車道內側安全斜坡水平寬固定為 22.5 cm（上斜 5 cm ＋ 下斜 17.5 cm）：
    - 當單側護欄底寬 ≧ 0.325 m 時，頂寬 ＝ 單側底寬 − 0.225 m（標準底寬 40cm → 頂寬 17.5cm）。
    - 當單側底寬過窄或未填淨寬時，退回標準比例（17.5 / 40）並設 0.08 m 安全下限。
    """
    if railing_width_m <= 0:
        return 0.175
    if railing_width_m >= 0.325:
        return round(railing_width_m - 0.225, 3)
    return round(max(0.08, railing_width_m * (17.5 / 40.0)), 3)


def railing_spec_dict(
    railing_type: str,
    railing_height: float = 0.0,
    railing_spacing: float = 0.0,
    railing_width: float = 0.0,
) -> dict:
    """依護欄型式回傳標準詳圖幾何規格（供 cad.json 步驟 3 上構繪製）。"""
    rt = normalize_railing_type(railing_type)
    base: dict = {'type': rt, 'height_m': round(railing_height, 3) if railing_height > 0 else 0.0}
    if rt in (RAILING_NJ_A, RAILING_NJ_A_PIPE):
        bw_cm = round(railing_width * 100.0, 1) if railing_width > 0 else 40.0
        tw_cm = round(nj_type_a_top_width(railing_width) * 100.0, 1)
        base.update({
            'family': 'new_jersey', 'subtype': 'Type-A',
            'base_width_cm': bw_cm, 'top_width_cm': tw_cm,
            'inner_slope_horiz_cm': 22.5, 'std_height_cm': 85,
            'top_pipe_count': 1 if rt == RAILING_NJ_A_PIPE else 0,
        })
        if rt == RAILING_NJ_A_PIPE:
            base.update({'pipe_od_mm': 140, 'post_height_mm': 310})
    elif rt in (RAILING_NJ_B, RAILING_NJ_B_PIPE):
        base.update({
            'family': 'new_jersey', 'subtype': 'Type-B',
            'base_width_cm': 30, 'top_width_cm': 30, 'overhang_cm': 10, 'std_height_cm': 85,
            'top_pipe_count': 1 if rt == RAILING_NJ_B_PIPE else 0,
        })
        if rt == RAILING_NJ_B_PIPE:
            base.update({'pipe_od_mm': 140, 'post_height_mm': 310})
    elif rt == RAILING_OPEN_2PIPE:
        base.update({'family': 'open_steel', 'pipe_count': 2, 'pipe_od_mm': [140, 140], 'post_height_mm': 600})
    elif rt == RAILING_OPEN_3PIPE:
        base.update({'family': 'open_steel', 'pipe_count': 3, 'pipe_od_mm': [140, 114.3, 114.3], 'curb_height_cm': 50, 'curb_base_cm': 40, 'curb_top_cm': 35, 'post_height_mm': 730})
    elif rt == RAILING_OPEN_OLD:
        base.update({'family': 'open_concrete', 'rail_count': 2, 'material': 'RC'})
    elif rt == RAILING_BLOCK_SPACED:
        sp = railing_spacing if railing_spacing > 0 else DEFAULT_RAILING_SPACING
        base.update({'family': 'block', 'continuous': False, 'base_width_cm': 35, 'top_width_cm': 30, 'chamfer_cm': 3, 'std_height_cm': 50, 'block_length_cm': 100, 'spacing_m': round(sp, 3)})
    else:
        base.update({'family': 'block', 'continuous': True})
    return base


def is_solid_slab(girder_type: str) -> bool:
    """是否為實心板梁（實心板／實心版梁；不含具有多支預鑄主梁的空心／版梁）。"""
    t = str(girder_type or '').strip()
    return bool(re.search(r'實心[板版]|solid\s*slab', t, re.I))


def is_box_culvert(girder_type: str, bridge_code: str = '') -> bool:
    """判斷是否為箱涵構造（主梁型式／結構型式含「箱涵」或「涵洞」）。"""
    gt = str(girder_type or '').strip()
    bc = str(bridge_code or '').strip()
    return bool(re.search(r'箱涵|涵洞|box\s*culvert', gt, re.I) or re.search(r'箱涵', bc))


def classify_section_kind(girder_type: str, girder_material: str = '', bridge_code: str = '',
                          structure_type: str = '') -> str:
    """依主梁型式與主梁材質判斷橫斷面種類：
    - box_culvert：箱涵構造（四方體，頂板＋底板＋端牆A1/A2＋多跨中隔板P1，上下緣三角形截角）
    - solid_slab：實心板梁
    - pci：I型梁 + 預力混凝土（或主梁型式含 PCI／預力I）
    - steel_i：I型梁／H型鋼 + 鋼結構
    - steel_box：箱型梁 + 鋼結構
    - concrete_box：箱型梁 + 混凝土／預力
    - t_girder：T型梁
    - other：其他
    """
    gt = str(girder_type or '').strip()
    gm = str(girder_material or '').strip()
    is_steel_mat = bool(re.search(r'鋼|steel', gm, re.I) and not re.search(r'鋼筋|預力', gm, re.I))
    # 網站的箱涵沒有「主梁型式」欄（空白），「矩形箱涵」記在「結構型式」；已明確填寫主梁型式時以主梁型式為準
    if is_box_culvert(gt or str(structure_type or ''), bridge_code):
        return KIND_BOX_CULVERT
    if is_solid_slab(gt):
        return KIND_SOLID_SLAB
    if re.search(r'箱', gt) and '箱涵' not in gt:
        if is_steel_mat or (re.search(r'鋼', gt) and not re.search(r'鋼筋', gt)):
            return KIND_STEEL_BOX
        return KIND_CONCRETE_BOX
    if re.search(r'T\s*型|T\s*梁|T\s*樑', gt, re.I):
        return KIND_T_GIRDER
    is_i = bool(re.search(r'I\s*型|I\s*梁|I\s*樑|H\s*型|PCI|工字', gt, re.I))
    if is_i:
        if is_steel_mat or re.search(r'H\s*型', gt, re.I):
            return KIND_STEEL_I
        if re.search(r'預力|PC', gm, re.I) or re.search(r'PCI|預力', gt, re.I):
            return KIND_PCI
        if re.search(r'鋼', gt) and not re.search(r'鋼筋', gt):
            return KIND_STEEL_I
        return KIND_OTHER
    return KIND_OTHER


_SPAN_LABEL_RE = re.compile(r'(?:[sS]\s*\d+|第\s*\d+\s*[跨孔])\s*[=:]?\s*')          # S1=、第1跨：
_SPAN_TOKEN = r'(?:(\d+)\s*[@*×xX]\s*)?(\d+(?:\.\d+)?)\s*(?:公尺|米|[mM])?'
_SPAN_LIST_RE = re.compile(rf'\s*{_SPAN_TOKEN}(?:(?:\s*[+,、;/]\s*|\s+){_SPAN_TOKEN})*\s*')


def parse_span_distribution(text, spans=None) -> list[float]:
    """跨數分配 → 各跨跨長（m）；製圖區、DXF 與 cad.json 共用。無法判讀時回傳空清單（由呼叫端以總長平均）。

    支援 2@15M+1@18M、2@15+18、15+15+18、1*35+1*35.5、15、15、18、S1=15 S2=18 等寫法（全形亦可）。
    只列數字而沒有「跨數@跨長」時，數字個數須與跨數相符，避免把單一數字或其他備註誤當跨長。
    """
    raw = unicodedata.normalize('NFKC', str(text or '')).strip()
    clean = _SPAN_LABEL_RE.sub(' ', raw).strip()
    if _SPAN_LIST_RE.fullmatch(clean):
        tokens = [(c, float(v)) for c, v in re.findall(_SPAN_TOKEN, clean)]
    else:                      # 夾雜其他文字：只取明確的「跨數@跨長」
        tokens = [(c, float(v)) for c, v in re.findall(r'(\d+)\s*[@*×xX]\s*(\d+(?:\.\d+)?)', raw)]
    out = [v for c, v in tokens for _ in range(max(1, int(c or 1))) if v > 0]
    if not any(c for c, _v in tokens):
        n = to_float(spans)
        if len(out) < 2 or (n and n >= 1 and len(out) != int(round(n))):
            return []
    return out


def max_span_from_text(distribution: str = '', length=None, spans=None) -> float | None:
    """從跨數分配（例：'1@35M+1@35.5M'、'2@40M'）或「橋長÷跨數」推算代表跨徑（公尺）。"""
    text = str(distribution or '').strip()
    found: list[float] = parse_span_distribution(text, spans)
    if text and not found:
        for m in re.finditer(r'(?:\d+\s*[@×xX*]\s*)?(\d+(?:\.\d+)?)\s*[mM]?', text):
            # 避免把 "2@40M" 前面的跨數 2 當成跨徑
            token = m.group(0)
            if '@' in token or '×' in token or 'x' in token.lower() or '*' in token:
                val = float(m.group(1))
                found.append(val)
        if not found:
            nums = [float(x) for x in re.findall(r'\d+(?:\.\d+)?', text)]
            if nums:
                found.extend(nums)
    if found:
        return max(found)
    l_val = to_float(length)
    s_val = to_float(spans)
    if l_val and l_val > 0:
        if s_val and s_val > 0:
            return round(l_val / s_val, 2)
        return l_val
    return None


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


def auto_distribute_widths(
    full_width: float,
    girder_count: int,
    girder_width: float,
    *,
    cantilever_width: float | None = None,
    inner_slab_width: float | None = None,
) -> tuple[float, float] | None:
    """依全寬、主梁數量與大梁寬度自動分配 (懸臂板寬, 梁與梁間板寬)，確保總和精準等於全寬且不超出。

    - 若已指定懸臂板寬 → 剩餘寬度均分給 (N-1) 個內梁板間距。
    - 若已指定梁與梁間板寬 → 剩餘寬度均分給左右兩側懸臂板。
    - 若兩者皆未指定 → 依典型比例（懸臂板寬 ≈ 0.45 × 內梁板寬，或單梁時全由懸臂均分）自動分配。
    若大梁總寬本身已超過全寬，回傳 None。
    """
    if full_width <= 0 or girder_count <= 0 or girder_width <= 0:
        return None
    rem = full_width - girder_count * girder_width
    if rem < -1e-6:
        return None
    rem = max(0.0, rem)
    bays = max(0, girder_count - 1)
    if bays == 0:
        return round(rem / 2.0, 3), 0.0
    if cantilever_width is not None and cantilever_width >= 0 and (inner_slab_width is None or inner_slab_width <= 0):
        inner_rem = rem - 2.0 * cantilever_width
        if inner_rem >= -1e-6:
            return round(cantilever_width, 3), round(max(0.0, inner_rem) / bays, 3)
    if inner_slab_width is not None and inner_slab_width >= 0 and (cantilever_width is None or cantilever_width <= 0):
        cant_rem = rem - bays * inner_slab_width
        if cant_rem >= -1e-6:
            return round(max(0.0, cant_rem) / 2.0, 3), round(inner_slab_width, 3)
    # 兩者皆未指定（或已超寬需重算）：預設懸臂寬約為內板寬的 0.45 倍
    # 2 * (0.45 * s) + bays * s = rem  =>  s = rem / (bays + 0.9)
    s = rem / (bays + 0.9)
    c = (rem - bays * s) / 2.0
    return round(c, 3), round(s, 3)


def spacing_from_cantilevers(
    seg_width: float,
    girder_count: int,
    girder_width: float,
    left_cantilever: float,
    right_cantilever: float,
) -> tuple[float, float] | None:
    """輸入左右懸臂板寬後，依剩餘長度與主梁數量換算 (梁與梁間距, 梁與梁間板寬)。

    分段全寬公式：W = c_L + c_R + N*b + (N-1)*s，其中梁中心距 S = b + s。
    - N >= 2：s = (W - c_L - c_R - N*b) / (N - 1)，S = b + s（並防進位超過段寬）。
    - N == 1：無內梁間距，回傳 (0.0, 0.0)（前提 c_L + c_R + b <= W）。
    若剩餘寬度不足或必要參數不足，回傳 None。
    """
    if seg_width <= 0 or girder_count <= 0 or girder_width <= 0 or left_cantilever < 0 or right_cantilever < 0:
        return None
    rem = seg_width - left_cantilever - right_cantilever - girder_count * girder_width
    if rem < -1e-6:
        return None
    rem = max(0.0, rem)
    bays = girder_count - 1
    if bays == 0:
        return 0.0, 0.0
    raw_s = rem / bays
    s = round(raw_s, 3)
    if left_cantilever + right_cantilever + girder_count * girder_width + bays * s > seg_width + 1e-6:
        s = math.floor(raw_s * 1000.0 + 1e-9) / 1000.0
    spacing = round(girder_width + s, 3)
    return spacing, s


def spacing_from_cantilever(
    full_width: float,
    girder_count: int,
    girder_width: float,
    cantilever_width: float,
) -> tuple[float, float] | None:
    """對稱懸臂版本（左懸臂 = 右懸臂 = cantilever_width）。"""
    return spacing_from_cantilevers(full_width, girder_count, girder_width, cantilever_width, cantilever_width)


def width_from_dimensions(
    girder_count: int,
    girder_width: float,
    left_cantilever: float,
    right_cantilever: float,
    inner_slab_width: float = 0.0,
) -> float | None:
    """依主梁數、大梁寬、左右懸臂與梁間板寬推算段寬：W = c_L + c_R + N*b + (N-1)*s。
    用於擴建分組「鎖定梁間距 → 自動推算段寬」模式，避免調整懸臂或梁間距時失鎖。
    """
    if girder_count <= 0 or girder_width <= 0 or left_cantilever < 0 or right_cantilever < 0 or inner_slab_width < 0:
        return None
    bays = max(0, girder_count - 1)
    total = left_cantilever + right_cantilever + girder_count * girder_width + bays * inner_slab_width
    return round(total, 3)


def width_from_spacing(
    girder_count: int,
    girder_width: float,
    left_cantilever: float,
    right_cantilever: float,
    girder_spacing: float = 0.0,
) -> tuple[float, float] | None:
    """依主梁數、大梁寬、左右懸臂與梁中心距推算 (段寬, 梁間板寬)。
    - N == 1：無內梁間距，回傳 (c_L + c_R + b, 0.0)。
    - N >= 2：s = S - b（須 S >= b），W = c_L + c_R + N*b + (N-1)*s。
    """
    if girder_count <= 0 or girder_width <= 0 or left_cantilever < 0 or right_cantilever < 0:
        return None
    if girder_count == 1:
        return round(left_cantilever + right_cantilever + girder_width, 3), 0.0
    if girder_spacing < girder_width - 1e-6:
        return None
    inner_w = round(max(0.0, girder_spacing - girder_width), 3)
    seg_w = width_from_dimensions(girder_count, girder_width, left_cantilever, right_cantilever, inner_w)
    if seg_w is None:
        return None
    return seg_w, inner_w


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


# 實心板梁不需顯示／輸出的大梁細部欄位（保留橋面板厚 deck）
SOLID_SLAB_HIDDEN_FIELDS: frozenset[str] = frozenset({
    'girder_count', 'girder_height', 'girder_width', 'girder_spacing',
    'cantilever_width', 'inner_slab_width', 't_haunch_height', 'pci_dimensions', 'section',
})


def hidden_section_fields(kind: str, girder_type: str = '') -> set[str]:
    """依橋型判讀結果回傳應隱藏／不輸出的斷面欄位鍵名。

    - 實心板梁：除橋面板厚外，其餘大梁細部欄位皆不顯示／不輸出。
    - T 型梁：不列出 I 型梁專屬欄位（預力I梁尺寸資料）。
    - I 型梁（預力混凝土）：不列出 T 型梁專屬欄位（T梁斜板高）。
    - I 型梁（鋼結構）：不列出 T 梁斜板高與預力I梁尺寸資料。
    - 其他型式：依型式字樣隱藏不相關專屬欄位。
    """
    if kind == KIND_BOX_CULVERT:
        return set(SOLID_SLAB_HIDDEN_FIELDS)
    culvert_only = {'bottom_slab', 'headwall_thickness', 'midwall_thickness',
                    'culvert_haunch_width', 'culvert_haunch_height',
                    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height'}
    if kind == KIND_SOLID_SLAB:
        return set(SOLID_SLAB_HIDDEN_FIELDS) | culvert_only
    if kind == KIND_T_GIRDER:
        return {'pci_dimensions'} | culvert_only
    if kind == KIND_PCI:
        return {'t_haunch_height'} | culvert_only
    if kind == KIND_STEEL_I:
        return {'t_haunch_height', 'pci_dimensions'} | culvert_only
    gt = str(girder_type or '').upper()
    if 'I' in gt:
        return {'t_haunch_height'} | culvert_only
    if 'T' in gt:
        return {'pci_dimensions'} | culvert_only
    return {'t_haunch_height', 'pci_dimensions'} | culvert_only


@dataclass
class SegmentModel:
    """擴建／併聯橋梁的單一獨立斷面區段（所有長度單位皆為 m，pci_spec 為 cm）。"""
    index: int = 1
    label: str = ''
    x_offset: float = 0.0
    width: float = 0.0
    kind: str = KIND_OTHER
    girder_type: str = ''
    girder_material: str = ''
    deck_thickness: float = 0.0
    girder_count: int = 0
    girder_height: float = 0.0
    girder_width: float = 0.0
    left_cantilever: float = 0.0
    right_cantilever: float = 0.0
    inner_slab_width: float = 0.0
    girder_spacing: float = 0.0
    t_haunch_height: float = 0.0
    pci_spec: dict[str, float | str] | None = None
    pci_dimensions: str = ''
    label_prefix: str = 'G'
    label_start: int = 1
    label_direction: str = 'left'
    girder_labels: list[str] = field(default_factory=list)
    girder_centers_x: list[float] = field(default_factory=list)   # 距全橋最左緣 X 座標 (m)
    allocated_width: float = 0.0
    width_diff: float = 0.0
    exceeds_segment_width: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def kind_label(self) -> str:
        return {
            KIND_SOLID_SLAB: '實心板梁',
            KIND_PCI: '預力I梁',
            KIND_T_GIRDER: 'T型梁',
            KIND_STEEL_I: '鋼I梁',
            KIND_OTHER: self.girder_type or '一般斷面',
        }.get(self.kind, self.girder_type or '一般斷面')

    def to_cad_dict(self) -> dict:
        out: dict = {
            'index': self.index,
            'label': self.label or f'段{self.index}',
            'x_offset': round(self.x_offset, 3),
            'width': round(self.width, 3),
            'kind': self.kind,
            'kind_label': self.kind_label,
            'girder_type': self.girder_type,
            'girder_material': self.girder_material,
            'deck_thickness': self.deck_thickness,
        }
        if self.kind == KIND_SOLID_SLAB:
            return out
        out.update({
            'girder_count': self.girder_count,
            'girder_height': self.girder_height,
            'girder_width': self.girder_width,
            'left_cantilever': self.left_cantilever,
            'right_cantilever': self.right_cantilever,
            'inner_slab_width': self.inner_slab_width,
            'girder_spacing': round(self.girder_spacing, 3),
            'label_prefix': self.label_prefix,
            'label_start': self.label_start,
            'label_direction': self.label_direction,
            'girder_labels': list(self.girder_labels),
            'girder_centers_x_m': [round(x, 3) for x in self.girder_centers_x],
            'allocated_width': round(self.allocated_width, 3),
            'exceeds_segment_width': self.exceeds_segment_width,
        })
        hidden = hidden_section_fields(self.kind, self.girder_type)
        if 't_haunch_height' not in hidden:
            out['t_haunch_height'] = self.t_haunch_height
        if 'pci_dimensions' not in hidden:
            out['pci_spec_cm'] = dict(self.pci_spec) if self.pci_spec else None
        return out


@dataclass
class SectionModel:
    """即時繪製橫斷面圖與 CAD 匯出用的完整斷面幾何模型（支援單一斷面與多段擴建斷面）。"""
    kind: str = KIND_OTHER
    girder_type: str = ''
    girder_material: str = ''
    span_m: float | None = None

    full_width: float = 0.0
    net_width: float = 0.0
    railing_type: str = RAILING_BLOCK_CONTINUOUS
    railing_width: float = 0.0
    railing_height: float = 0.0
    railing_spacing: float = 0.0      # 塊狀護欄(間隔式) 淨距 (m)，預設 0.5
    open_railing: OpenRailing | None = None    # 舊式穿透式護欄細部；沒填為 None（側視圖畫整塊）
    deck_thickness: float = 0.0

    girder_count: int = 0
    girder_height: float = 0.0
    girder_width: float = 0.0
    cantilever_width: float = 0.0
    inner_slab_width: float = 0.0
    girder_spacing: float = 0.0       # 中心距 = girder_width + inner_slab_width
    t_haunch_height: float = 0.0      # T 梁 45° 斜板高 (m)
    pci_spec: dict[str, float | str] | None = None
    steel_spec: dict[str, float | str | bool] | None = None   # H型鋼 / 鋼箱型梁規格 (mm)
    box_spec: dict[str, float] | None = None                  # 混凝土箱型梁參數 (m)
    # 箱涵專用參數（類似實心板梁：頂板厚 = deck_thickness，另增底板厚、端牆厚 A1/A2、多跨中隔板厚 P1…）
    bottom_slab_thickness: float = 0.0
    headwall_thickness: float = 0.0
    midwall_thickness: float = 0.0
    culvert_haunch_w: float | None = None   # 箱涵上斜板寬（只由使用者輸入；None＝未填，0＝無斜板）
    culvert_haunch_h: float | None = None   # 箱涵上斜板高（同上）
    culvert_haunch_bot_w: float | None = None   # 箱涵下斜板寬（同上）
    culvert_haunch_bot_h: float | None = None   # 箱涵下斜板高（同上）
    culvert_clear_h: float = 0.0
    culvert_spans: int = 1

    # 擴建／分段與主梁起始點標註
    section_group: str = ''
    girder_origin: str = ORIGIN_LEFT
    segments: list[SegmentModel] = field(default_factory=list)
    joints: list[float] = field(default_factory=list)
    girder_labels: list[str] = field(default_factory=list)
    girder_centers_x: list[float] = field(default_factory=list)

    allocated_width: float = 0.0
    width_diff: float = 0.0           # allocated_width - full_width (>0 代表超出全寬)
    exceeds_full_width: bool = False
    warnings: list[str] = field(default_factory=list)
    info_notes: list[str] = field(default_factory=list)

    @property
    def is_widened(self) -> bool:
        return len(self.segments) >= 2

    @property
    def is_culvert(self) -> bool:
        return self.kind == KIND_BOX_CULVERT and not self.is_widened

    @property
    def is_slab_like(self) -> bool:
        """沒有主梁的單一斷面（實心板梁／箱涵）：主梁高一律為 0。"""
        return self.kind in (KIND_SOLID_SLAB, KIND_BOX_CULVERT) and not self.is_widened

    @property
    def max_girder_height(self) -> float:
        if self.is_widened:
            hs = [s.girder_height for s in self.segments if s.kind != KIND_SOLID_SLAB and s.girder_height > 0]
            return max(hs) if hs else 0.0
        return 0.0 if self.is_slab_like else self.girder_height

    @property
    def is_steel(self) -> bool:
        """主梁是否為純鋼結構（H型鋼、鋼箱型梁或材質為鋼結構，不含鋼筋／預力混凝土）。"""
        if self.kind in (KIND_STEEL_I, KIND_STEEL_BOX):
            return True
        gm = str(self.girder_material or '')
        return bool(re.search(r'鋼|steel', gm, re.I) and not re.search(r'鋼筋|預力', gm, re.I))

    @property
    def kind_label(self) -> str:
        if self.is_widened:
            seg_txt = '+'.join(
                f'{s.girder_count}{s.kind_label}' if s.kind != KIND_SOLID_SLAB else s.kind_label
                for s in self.segments
            )
            return f'擴建分段（{self.section_group or seg_txt}）'
        return {
            KIND_BOX_CULVERT: '箱涵構造',
            KIND_SOLID_SLAB: '實心板梁（板橋）',
            KIND_PCI: '預力混凝土 I 型梁（PCI）',
            KIND_T_GIRDER: 'T 型梁',
            KIND_STEEL_I: '鋼結構 H 型鋼梁',
            KIND_STEEL_BOX: '鋼結構箱型梁',
            KIND_CONCRETE_BOX: '混凝土箱型梁',
            KIND_OTHER: self.girder_type or '一般斷面',
        }.get(self.kind, self.girder_type or '一般斷面')

    @property
    def is_width_defined(self) -> bool:
        if self.is_widened:
            return any(s.width > 0 for s in self.segments)
        return self.girder_count > 0 and (self.girder_width > 0 or self.cantilever_width > 0 or self.inner_slab_width > 0)

    def flat_girders_cad(self) -> list[dict]:
        """平攤全橋每支主梁的精準位置與標註（供 CAD 步驟 4 下構繪製與步驟 5 維修位置標註）。
        T 型梁依工程慣例自動標註左右斜板條件：與懸臂板交界側垂直（無斜板）、面對梁間板側採 45° 斜板。
        """
        items: list[dict] = []
        if self.is_widened:
            for seg in self.segments:
                if seg.kind == KIND_SOLID_SLAB or seg.girder_count <= 0:
                    continue
                n = len(seg.girder_centers_x)
                for idx, (lbl, cx) in enumerate(zip(seg.girder_labels, seg.girder_centers_x)):
                    from_orig = round(self.full_width - cx, 3) if (self.girder_origin == ORIGIN_RIGHT and self.full_width > 0) else round(cx, 3)
                    entry = {
                        'label': lbl,
                        'segment': seg.index,
                        'kind': seg.kind,
                        'center_x_m': round(cx, 3),
                        'center_x_from_origin_m': from_orig,
                        'width_m': seg.girder_width,
                        'height_m': seg.girder_height,
                    }
                    if seg.kind == KIND_T_GIRDER:
                        entry['left_haunch'] = idx > 0
                        entry['right_haunch'] = idx < n - 1
                    items.append(entry)
        elif self.kind != KIND_SOLID_SLAB and self.girder_count > 0:
            n = len(self.girder_centers_x)
            for idx, (lbl, cx) in enumerate(zip(self.girder_labels, self.girder_centers_x)):
                from_orig = round(self.full_width - cx, 3) if (self.girder_origin == ORIGIN_RIGHT and self.full_width > 0) else round(cx, 3)
                entry = {
                    'label': lbl,
                    'segment': 1,
                    'kind': self.kind,
                    'center_x_m': round(cx, 3),
                    'center_x_from_origin_m': from_orig,
                    'width_m': self.girder_width,
                    'height_m': self.girder_height,
                }
                if self.kind == KIND_T_GIRDER:
                    entry['left_haunch'] = idx > 0
                    entry['right_haunch'] = idx < n - 1
                items.append(entry)
        return items

    def end_view(self, span_no: int, mirrored: bool = False) -> 'SectionModel':
        """指定橋跨與觀看方向的橫斷面：主梁編號加跨號（1G1）；mirrored＝左右對調（由 A2 往 A1 看的 A1 端）。"""
        fw = self.full_width

        def view(m, **kw):
            pre = str(max(1, int(span_no or 1)))
            labels = [f'{pre}{t}' if t and not t[0].isdigit() else t for t in m.girder_labels]
            if not mirrored:
                return replace(m, girder_labels=labels, **kw)
            return replace(m, girder_labels=labels[::-1], girder_centers_x=[fw - x for x in reversed(m.girder_centers_x)], **kw)

        if not mirrored:
            return view(self, segments=[view(sg) for sg in self.segments])
        segs = [view(sg, x_offset=fw - sg.x_offset - sg.width, left_cantilever=sg.right_cantilever,
                     right_cantilever=sg.left_cantilever) for sg in reversed(self.segments)]
        origin = {ORIGIN_LEFT: ORIGIN_RIGHT, ORIGIN_RIGHT: ORIGIN_LEFT}.get(self.girder_origin, self.girder_origin)
        n_joint = max(0, len(self.segments) - 1)
        return view(self, segments=segs, joints=self.joints[:n_joint][::-1], girder_origin=origin)

    def joint_positions_cad(self) -> list[dict]:
        out: list[dict] = []
        if not self.is_widened:
            return out
        for i, jw in enumerate(self.joints[: max(0, len(self.segments) - 1)]):
            left_seg = self.segments[i]
            out.append({
                'index': i + 1,
                'between': [left_seg.label or f'段{left_seg.index}', self.segments[i + 1].label or f'段{i + 2}'],
                'x_start_m': round(left_seg.x_offset + left_seg.width, 3),
                'width_m': round(jw, 3),
            })
        return out

    def to_cad_dict(self) -> dict:
        out: dict = {
            'kind': self.kind,
            'kind_label': self.kind_label,
            'is_widened': self.is_widened,
            'girder_origin': self.girder_origin,
            'girder_type': self.girder_type,
            'girder_material': self.girder_material,
            'span_m': self.span_m,
            'full_width': self.full_width,
            'net_width': self.net_width,
            'railing_type': self.railing_type,
            'railing_width': round(self.railing_width, 3),
            'railing_height': self.railing_height,
            'railing_spec': railing_spec_dict(self.railing_type, self.railing_height, self.railing_spacing, self.railing_width),
            'deck_thickness': self.deck_thickness,
        }
        if self.railing_type == RAILING_BLOCK_SPACED:
            out['railing_spacing'] = round(self.railing_spacing or DEFAULT_RAILING_SPACING, 3)
        if self.open_railing is not None:
            out['railing_spec']['detail'] = asdict(self.open_railing)
        if self.is_widened:
            out.update({
                'section_group': self.section_group,
                'segments': [s.to_cad_dict() for s in self.segments],
                'joints': self.joint_positions_cad(),
                'girders': self.flat_girders_cad(),
                'allocated_width': round(self.allocated_width, 3),
                'exceeds_full_width': self.exceeds_full_width,
            })
            return out
        if self.kind == KIND_BOX_CULVERT:
            out['culvert'] = {k: round(v, 3) if isinstance(v, float) else v for k, v in culvert_geometry(self).items()}
            return out
        if self.kind == KIND_SOLID_SLAB:
            return out
        out.update({
            'girder_count': self.girder_count,
            'girder_height': self.girder_height,
            'girder_width': self.girder_width,
            'cantilever_width': self.cantilever_width,
            'inner_slab_width': self.inner_slab_width,
            'girder_spacing': round(self.girder_spacing, 3),
            'girder_labels': list(self.girder_labels),
            'girders': self.flat_girders_cad(),
            'allocated_width': round(self.allocated_width, 3),
            'exceeds_full_width': self.exceeds_full_width,
        })
        hidden = hidden_section_fields(self.kind, self.girder_type)
        if 't_haunch_height' not in hidden:
            out['t_haunch_height'] = self.t_haunch_height
        if 'pci_dimensions' not in hidden:
            out['pci_spec_cm'] = dict(self.pci_spec) if self.pci_spec else None
        return out


def _culvert_haunch(w: float | None, h: float | None, cell_w: float, clr_h: float) -> tuple[float, float] | None:
    """手動輸入的斜板寬、高（不超過半孔）；兩項未填回傳 None，只填一項以 45° 計，任一為 0 視為無斜板。"""
    if w is None and h is None:
        return None
    w, h = (h if w is None else w), (w if h is None else h)
    if w <= 0 or h <= 0:
        return 0.0, 0.0
    return min(w, cell_w / 2.0), min(h, clr_h / 2.0)


def culvert_geometry(m: SectionModel) -> dict:
    """箱涵四方體尺寸（m）：畫面橫斷面與 DXF 共用。橫向為 A1→A2（跨距方向），原點為底板底左緣。"""
    n = max(1, int(m.culvert_spans or 1))
    top_t = max(0.20, float(m.deck_thickness or 0.35))
    bot_t = max(0.20, float(m.bottom_slab_thickness or top_t))
    hw_t = max(0.20, float(m.headwall_thickness or 0.35))
    mw_t = max(0.20, float(m.midwall_thickness or 0.35))
    clr_h = max(1.0, float(m.culvert_clear_h or 2.0))
    tot_w = max(2.5, float(m.span_m or m.full_width or (3.2 * n + 0.7)))
    if n >= 2 and m.span_m and m.span_m > 0:
        tot_w = max(tot_w, m.span_m * n)
    cell_w = max(0.6, (tot_w - 2.0 * hw_t - (n - 1) * mw_t) / n)
    top = _culvert_haunch(m.culvert_haunch_w, m.culvert_haunch_h, cell_w, clr_h)
    bot = _culvert_haunch(m.culvert_haunch_bot_w, m.culvert_haunch_bot_h, cell_w, clr_h)
    if top is None and bot is None:                   # 上下都未輸入：示意截角
        top_w, top_h = min(cell_w * 0.22, 0.60), min(clr_h * 0.16, 0.25)
        bot_w = bot_h = min(cell_w * 0.14, clr_h * 0.14, 0.20)
    else:                                             # 只填上或下一組時，另一組同尺寸
        (top_w, top_h), (bot_w, bot_h) = top or bot, bot or top
    return {
        'cells': n, 'total_width': tot_w, 'total_height': top_t + clr_h + bot_t, 'cell_width': cell_w,
        'top_slab': top_t, 'bottom_slab': bot_t, 'headwall': hw_t, 'midwall': mw_t, 'clear_height': clr_h,
        'haunch_top_w': top_w, 'haunch_top_h': top_h, 'haunch_bottom_w': bot_w, 'haunch_bottom_h': bot_h,
    }


def layout_girder_height(m: SectionModel) -> float:
    """出圖排版估算圖框用的「板下高度」：箱涵為淨高＋底板，其餘為主梁高（未填 1.0 m）。"""
    if m.is_culvert:
        geo = culvert_geometry(m)
        return geo['total_height'] - geo['top_slab']
    return float(m.girder_height or 1.0)


def culvert_cell_polygon(geo: dict, index: int) -> list[tuple[float, float]]:
    """第 index 孔（0 起算）內緣八角形（含上下截角），Y 向上、原點為底板底左緣。"""
    x_l = geo['headwall'] + index * (geo['cell_width'] + geo['midwall'])
    x_r = x_l + geo['cell_width']
    y_b = geo['bottom_slab']
    y_t = y_b + geo['clear_height']
    ctw, cth, cbw, cbh = (geo[f'haunch_{k}'] for k in ('top_w', 'top_h', 'bottom_w', 'bottom_h'))
    pts = [(x_l + ctw, y_t), (x_r - ctw, y_t), (x_r, y_t - cth), (x_r, y_b + cbh),
           (x_r - cbw, y_b), (x_l + cbw, y_b), (x_l, y_b + cbh), (x_l, y_t - cth)]
    # 無斜板或斜板占滿半孔時相鄰頂點重合，去除重複點
    return [p for i, p in enumerate(pts) if max(abs(p[0] - pts[i - 1][0]), abs(p[1] - pts[i - 1][1])) > 1e-6]


def _compute_segment_model(
    seg_raw: dict,
    *,
    index: int,
    x_offset: float,
    span_m: float | None,
    default_deck: float,
    default_gt: str,
    default_gm: str,
) -> SegmentModel:
    label = str(seg_raw.get('label') or f'段{index}').strip() or f'段{index}'
    seg_w = to_float(seg_raw.get('width')) or 0.0
    gt = str(seg_raw.get('girder_type') or default_gt).strip()
    gm = str(seg_raw.get('girder_material') or default_gm).strip()
    kind = classify_section_kind(gt, gm)
    deck_t = to_float(seg_raw.get('deck')) or default_deck

    raw_cnt = to_float(seg_raw.get('girder_count'))
    g_cnt = int(round(raw_cnt)) if (raw_cnt is not None and raw_cnt >= 0) else 0
    g_h = to_float(seg_raw.get('girder_height')) or 0.0
    g_w = to_float(seg_raw.get('girder_width')) or 0.0
    lc = to_float(seg_raw.get('left_cantilever')) or 0.0
    rc = to_float(seg_raw.get('right_cantilever')) or 0.0
    inner_w = to_float(seg_raw.get('inner_slab_width')) or 0.0
    spacing = to_float(seg_raw.get('girder_spacing')) or 0.0
    t_haunch = to_float(seg_raw.get('t_haunch_height')) or 0.0
    pci_txt = str(seg_raw.get('pci_dimensions') or '')

    if kind == KIND_SOLID_SLAB:
        g_cnt = 0
        g_h = 0.0
        g_w = 0.0

    pci_spec = parse_pci_dimensions(pci_txt)
    if kind == KIND_PCI:
        if pci_spec is None and g_h > 0:
            pci_spec = build_pci_spec(span_m, g_h)
        elif pci_spec is not None and g_h > 0:
            pci_spec['GHT'] = round(g_h * 100.0, 1)
        if pci_spec is not None and g_w <= 0:
            g_w = round(float(pci_spec.get('GTF', 0)) / 100.0, 3)

    if spacing > 0 and inner_w <= 0 and g_w > 0:
        inner_w = max(0.0, round(spacing - g_w, 3))
    elif inner_w > 0 and g_w > 0:
        spacing = round(g_w + inner_w, 3)
    elif g_w > 0 and g_cnt > 1:
        spacing = round(g_w + inner_w, 3)

    pfx = str(seg_raw.get('label_prefix') or 'G').strip() or 'G'
    try:
        st_no = max(1, int(seg_raw.get('label_start') or 1))
    except (TypeError, ValueError):
        st_no = 1
    direction = 'right' if seg_raw.get('label_direction') == 'right' else 'left'
    g_labels = segment_girder_labels(g_cnt, pfx, st_no, direction)

    warnings: list[str] = []
    allocated = 0.0
    width_diff = 0.0
    exceeds = False
    centers_x: list[float] = []

    if kind != KIND_SOLID_SLAB and g_cnt > 0:
        eff_gw = g_w if g_w > 0 else (min(0.45, seg_w / (g_cnt * 3.0)) if seg_w > 0 else 0.4)
        if lc > 0 or rc > 0 or inner_w > 0 or g_w > 0:
            allocated = round(lc + rc + g_cnt * g_w + max(0, g_cnt - 1) * inner_w, 4)
            if seg_w > 0:
                width_diff = round(allocated - seg_w, 4)
                if width_diff > 0.001:
                    exceeds = True
                    warnings.append(f'{label} 斷面寬度分配 {allocated:.2f} m 超過段寬 {seg_w:.2f} m（超出 +{width_diff:.2f} m）')
            if kind == KIND_T_GIRDER and t_haunch > 0:
                if g_h > 0 and t_haunch > g_h:
                    warnings.append(f'{label} T梁斜板高 ({t_haunch:.2f} m) 大於大梁高 ({g_h:.2f} m)')
                if inner_w > 0 and 2.0 * t_haunch > inner_w + 1e-6:
                    warnings.append(f'{label} 雙側 45° 斜板 ({2*t_haunch:.2f} m) 超過梁間板寬 ({inner_w:.2f} m)')

        # 計算該段各支梁中心 X 座標（若尚未輸入懸臂／板寬則暫以均分示意）
        if lc > 0 or rc > 0 or inner_w > 0:
            use_lc, use_in = lc, inner_w
        elif seg_w > 0:
            rem = max(0.0, seg_w - g_cnt * eff_gw)
            if g_cnt == 1:
                use_lc, use_in = rem / 2.0, 0.0
            else:
                use_in = rem / (g_cnt - 1 + 0.6)
                use_lc = (rem - (g_cnt - 1) * use_in) / 2.0
        else:
            use_lc, use_in = 0.0, 0.0
        for i in range(g_cnt):
            centers_x.append(round(x_offset + use_lc + eff_gw / 2.0 + i * (eff_gw + use_in), 4))

    return SegmentModel(
        index=index,
        label=label,
        x_offset=round(x_offset, 4),
        width=seg_w,
        kind=kind,
        girder_type=gt,
        girder_material=gm,
        deck_thickness=deck_t,
        girder_count=g_cnt,
        girder_height=g_h,
        girder_width=g_w,
        left_cantilever=lc,
        right_cantilever=rc,
        inner_slab_width=inner_w,
        girder_spacing=spacing,
        t_haunch_height=t_haunch,
        pci_spec=pci_spec,
        pci_dimensions=pci_txt,
        label_prefix=pfx,
        label_start=st_no,
        label_direction=direction,
        girder_labels=g_labels,
        girder_centers_x=centers_x,
        allocated_width=allocated,
        width_diff=width_diff,
        exceeds_segment_width=exceeds,
        warnings=warnings,
    )


def compute_section_model(values: dict) -> SectionModel:
    """由總表欄位值字典（程式欄位鍵名 → 值）計算完整斷面模型（含單一斷面與多段擴建斷面）與全寬檢核。"""
    gt = str(values.get('girder_type') or '').strip()
    gm = str(values.get('girder_material') or '').strip()
    code = str(values.get('code') or '').strip()
    kind = classify_section_kind(gt, gm, code, str(values.get('structure_type') or ''))
    span_m = max_span_from_text(
        str(values.get('distribution') or ''),
        values.get('length'),
        values.get('spans'),
    )

    full_w = to_float(values.get('full_width')) or 0.0
    net_w = to_float(values.get('width_min')) or to_float(values.get('width_max')) or 0.0
    if full_w <= 0 and net_w > 0:
        full_w = net_w
    rail_w = max(0.0, (full_w - net_w) / 2.0) if (full_w > 0 and net_w > 0 and full_w >= net_w) else 0.0
    rail_type = normalize_railing_type(values.get('railing_type'))
    rail_h = to_float(values.get('railing')) or 0.0
    raw_rsp = to_float(values.get('railing_spacing'))
    rail_spacing = (raw_rsp if (raw_rsp is not None and raw_rsp > 0) else DEFAULT_RAILING_SPACING) if rail_type == RAILING_BLOCK_SPACED else 0.0
    deck_t = to_float(values.get('deck')) or 0.0

    raw_cnt = to_float(values.get('girder_count'))
    g_cnt = int(round(raw_cnt)) if (raw_cnt is not None and raw_cnt >= 0) else 0

    common = dict(
        kind=kind,
        girder_type=gt,
        girder_material=gm,
        span_m=span_m,
        full_width=full_w,
        net_width=net_w,
        railing_type=rail_type,
        railing_width=rail_w,
        railing_height=rail_h,
        railing_spacing=rail_spacing,
        open_railing=open_railing.parse(values.get('railing_detail'))[0] if rail_type == RAILING_OPEN_OLD else None,
        deck_thickness=deck_t,
    )

    # ── 擴建／分組斷面模式（斷面分組如 '2+3' 或已填擴建斷面資料）──
    sec_group = str(values.get('section_group') or '').strip().replace('＋', '+').replace(' ', '')
    group_counts = parse_section_group(sec_group)
    widened_raw = parse_widened_spec(str(values.get('widened_section') or ''))
    if len(group_counts) >= 2 or (widened_raw is not None and len(widened_raw.get('segments') or []) >= 2):
        return _compute_widened_section_model(values, common, sec_group, group_counts, widened_raw, g_cnt)

    # ── 一般單一斷面模式 ──
    return _compute_single_section_model(values, common, g_cnt)


def _compute_widened_section_model(values: dict, common: dict, sec_group: str, group_counts: list[int],
                                   widened_raw: dict | None, g_cnt: int) -> SectionModel:
    """擴建／分組斷面模式：依斷面分組或已填擴建斷面資料逐段計算，並檢核各段＋接縫總寬與主梁數。"""
    full_w = common['full_width']
    span_m = common['span_m']
    deck_t = common['deck_thickness']
    gt = common['girder_type']
    gm = common['girder_material']
    if widened_raw is None or (len(group_counts) >= 2 and len(widened_raw.get('segments') or []) != len(group_counts)):
        use_counts = group_counts if len(group_counts) >= 2 else [
            int(round(to_float(s.get('girder_count')) or 0)) for s in widened_raw['segments']
        ]
        widened_raw = build_default_widened_spec(use_counts, full_w, values)
    origin = str(widened_raw.get('girder_origin') or ORIGIN_LEFT)
    if origin not in (ORIGIN_LEFT, ORIGIN_RIGHT, ORIGIN_CUSTOM):
        origin = ORIGIN_LEFT
    widened_raw = apply_girder_numbering(widened_raw, origin)
    raw_segs = widened_raw.get('segments') or []
    raw_joints = [max(0.0, to_float(j) or 0.0) for j in (widened_raw.get('joints') or [])]
    while len(raw_joints) < len(raw_segs) - 1:
        raw_joints.append(0.05)
    raw_joints = raw_joints[: max(0, len(raw_segs) - 1)]

    segs: list[SegmentModel] = []
    cursor_x = 0.0
    warnings: list[str] = []
    info_notes: list[str] = []
    any_exceeds = False
    all_labels: list[str] = []
    all_centers: list[float] = []

    for idx, rs in enumerate(raw_segs):
        seg = _compute_segment_model(
            rs, index=idx + 1, x_offset=cursor_x, span_m=span_m,
            default_deck=deck_t, default_gt=gt, default_gm=gm,
        )
        segs.append(seg)
        all_labels.extend(seg.girder_labels)
        all_centers.extend(seg.girder_centers_x)
        if seg.exceeds_segment_width:
            any_exceeds = True
        warnings.extend(seg.warnings)
        cursor_x += seg.width
        if idx < len(raw_joints):
            cursor_x += raw_joints[idx]

    total_alloc = round(sum(s.width for s in segs) + sum(raw_joints), 4)
    total_diff = round(total_alloc - full_w, 4) if full_w > 0 else 0.0
    if full_w > 0 and total_diff > 0.001:
        any_exceeds = True
        warnings.insert(0, f'各段寬度＋接縫總計 {total_alloc:.2f} m 超出全寬 {full_w:.2f} m（超出 +{total_diff:.2f} m）')

    seg_sum_cnt = sum(s.girder_count for s in segs)
    if g_cnt > 0 and seg_sum_cnt != g_cnt:
        info_notes.append(f'分段梁數合計 ({seg_sum_cnt}) 與系統主梁總數 ({g_cnt}) 不同，請確認')

    eff_group = sec_group if len(group_counts) >= 2 else '+'.join(str(s.girder_count) for s in segs)
    return SectionModel(
        **common,
        girder_count=seg_sum_cnt,
        section_group=eff_group,
        girder_origin=origin,
        segments=segs,
        joints=raw_joints,
        girder_labels=all_labels,
        girder_centers_x=all_centers,
        allocated_width=total_alloc,
        width_diff=total_diff,
        exceeds_full_width=any_exceeds,
        warnings=warnings,
        info_notes=info_notes,
    )


def _compute_single_section_model(values: dict, common: dict, g_cnt: int) -> SectionModel:
    """一般單一斷面模式：主梁尺寸（含 PCI 規格與梁距／板寬互算）、主梁中心位置與寬度分配檢核。"""
    kind = common['kind']
    span_m = common['span_m']
    full_w = common['full_width']
    g_h = to_float(values.get('girder_height')) or 0.0
    g_w = to_float(values.get('girder_width')) or 0.0
    cant_w = to_float(values.get('cantilever_width')) or 0.0
    inner_w = to_float(values.get('inner_slab_width')) or 0.0
    spacing = to_float(values.get('girder_spacing')) or 0.0
    t_haunch = to_float(values.get('t_haunch_height')) or 0.0
    origin = str(values.get('girder_origin') or ORIGIN_LEFT)
    if origin not in (ORIGIN_LEFT, ORIGIN_RIGHT):
        origin = ORIGIN_LEFT

    if kind in (KIND_SOLID_SLAB, KIND_BOX_CULVERT):
        g_cnt = 0
        cant_w = inner_w = spacing = 0.0
        g_h = 0.0
        g_w = 0.0

    # 箱涵專用參數（頂板厚=deck_thickness，底板厚、端牆厚 A1/A2、中隔板厚 P1…、淨高、孔數）
    bot_slab = to_float(values.get('bottom_slab')) or 0.0
    headwall_t = to_float(values.get('headwall_thickness')) or 0.0
    midwall_t = to_float(values.get('midwall_thickness')) or 0.0
    culv_h = (to_float(values.get('height_now')) or to_float(values.get('height_prior'))
              or to_float(values.get('site_clear_height')) or 0.0)
    raw_sp = to_float(values.get('spans'))
    culv_spans = max(1, int(round(raw_sp))) if (raw_sp is not None and raw_sp >= 1) else 1
    if kind == KIND_BOX_CULVERT:
        if bot_slab <= 0:
            bot_slab = common['deck_thickness'] if common['deck_thickness'] > 0 else 0.35
        if headwall_t <= 0:
            headwall_t = 0.35
        if midwall_t <= 0:
            midwall_t = 0.35
        if culv_h <= 0:
            culv_h = 2.0

    # PCI / H型鋼 / 鋼箱型梁 / 混凝土箱型梁規格解析與推算
    pci_raw = str(values.get('pci_dimensions') or '')
    pci_spec = parse_pci_dimensions(pci_raw)
    steel_spec = None
    box_spec = None
    if kind == KIND_PCI:
        if pci_spec is None and g_h > 0:
            pci_spec = build_pci_spec(span_m, g_h)
        elif pci_spec is not None and g_h > 0:
            pci_spec['GHT'] = round(g_h * 100.0, 1)
        if pci_spec is not None and g_w <= 0:
            g_w = round(float(pci_spec.get('GTF', 0)) / 100.0, 3)
    elif kind == KIND_STEEL_I:
        steel_spec = match_h_beam_spec(g_h or 0.50, g_w, manual_text=pci_raw)
        if g_w <= 0:
            g_w = round(float(steel_spec['B']) / 1000.0, 3)
    elif kind == KIND_STEEL_BOX:
        steel_spec = match_steel_box_spec(g_h or 0.80, g_w, manual_text=pci_raw)
        if g_w <= 0:
            g_w = round(float(steel_spec['B']) / 1000.0, 3)
    elif kind == KIND_CONCRETE_BOX:
        box_spec = default_concrete_box_spec(g_h or 2.2, full_w or 10.0, cant_w, common['deck_thickness'])
        if g_cnt <= 0:
            g_cnt = 1
        if g_h <= 0:
            g_h = float(box_spec['H'])
        if g_w <= 0:
            g_w = float(box_spec['top_box_w'])
        if cant_w <= 0:
            cant_w = float(box_spec['cant_w'])

    # 梁與梁間距 <-> 梁與梁間板寬 互算
    if spacing > 0 and inner_w <= 0 and g_w > 0:
        inner_w = max(0.0, round(spacing - g_w, 3))
    elif inner_w > 0 and g_w > 0:
        spacing = round(g_w + inner_w, 3)
    elif spacing > 0 and inner_w > 0:
        pass
    elif g_w > 0 and g_cnt > 1:
        spacing = round(g_w + inner_w, 3)

    allocated, centers_x, exceeds, g_labels, warnings, width_diff = _single_section_layout(
        cant_w, full_w, g_cnt, g_h, g_w, inner_w, kind, origin, pci_spec, t_haunch)

    return SectionModel(
        **common,
        girder_count=g_cnt,
        girder_height=g_h,
        girder_width=g_w,
        cantilever_width=cant_w,
        inner_slab_width=inner_w,
        girder_spacing=spacing,
        t_haunch_height=t_haunch,
        pci_spec=pci_spec,
        steel_spec=steel_spec,
        box_spec=box_spec,
        bottom_slab_thickness=bot_slab,
        headwall_thickness=headwall_t,
        midwall_thickness=midwall_t,
        culvert_haunch_w=to_float(values.get('culvert_haunch_width')),
        culvert_haunch_h=to_float(values.get('culvert_haunch_height')),
        culvert_haunch_bot_w=to_float(values.get('culvert_haunch_bottom_width')),
        culvert_haunch_bot_h=to_float(values.get('culvert_haunch_bottom_height')),
        culvert_clear_h=culv_h,
        culvert_spans=culv_spans,
        girder_origin=origin,
        girder_labels=g_labels,
        girder_centers_x=centers_x,
        allocated_width=allocated,
        width_diff=width_diff,
        exceeds_full_width=exceeds,
        warnings=warnings,
    )

def _single_section_layout(cant_w, full_w, g_cnt, g_h, g_w, inner_w, kind, origin, pci_spec, t_haunch):
    """單一斷面主梁編號、中心位置（未填寬度時依全寬推估）、寬度分配與 T 梁斜板／PCI 尺寸檢核。"""
    warnings: list[str] = []
    allocated = 0.0
    width_diff = 0.0
    exceeds = False
    g_labels = segment_girder_labels(g_cnt, 'G', 1, origin) if kind != KIND_SOLID_SLAB else []
    centers_x: list[float] = []

    if kind != KIND_SOLID_SLAB and g_cnt > 0:
        eff_gw = g_w if g_w > 0 else (min(0.45, full_w / (g_cnt * 3.0)) if full_w > 0 else 0.4)
        if cant_w > 0 or inner_w > 0:
            use_c, use_in = cant_w, inner_w
        elif full_w > 0:
            rem = max(0.0, full_w - g_cnt * eff_gw)
            if g_cnt == 1:
                use_c, use_in = rem / 2.0, 0.0
            else:
                use_in = rem / (g_cnt - 1 + 0.9)
                use_c = (rem - (g_cnt - 1) * use_in) / 2.0
        else:
            use_c, use_in = 0.0, 0.0
        for i in range(g_cnt):
            centers_x.append(round(use_c + eff_gw / 2.0 + i * (eff_gw + use_in), 4))

    if kind != KIND_SOLID_SLAB and g_cnt > 0 and (g_w > 0 or cant_w > 0 or inner_w > 0):
        allocated = round(2.0 * cant_w + g_cnt * g_w + max(0, g_cnt - 1) * inner_w, 4)
        if full_w > 0:
            width_diff = round(allocated - full_w, 4)
            if width_diff > 0.001:
                exceeds = True
                warnings.append(f'斷面寬度分配 {allocated:.2f} m 超出全寬 {full_w:.2f} m（超出 +{width_diff:.2f} m）')
        if kind == KIND_T_GIRDER and t_haunch > 0:
            if g_h > 0 and t_haunch > g_h:
                warnings.append(f'T梁斜板高 ({t_haunch:.2f} m) 大於大梁高度 ({g_h:.2f} m)')
            if inner_w > 0 and 2.0 * t_haunch > inner_w + 1e-6:
                warnings.append(f'雙側 45° 斜板水平投影 ({2*t_haunch:.2f} m) 超過梁與梁間板寬 ({inner_w:.2f} m)')
        if kind == KIND_PCI and pci_spec is not None:
            ght = float(pci_spec.get('GHT', 0))
            flanges_sum = (float(pci_spec.get('TFT', 0)) + float(pci_spec.get('H1', 0)) +
                           float(pci_spec.get('H2', 0)) + float(pci_spec.get('H3', 0)) +
                           float(pci_spec.get('BFT', 0)))
            if ght > 0 and ght <= flanges_sum:
                warnings.append(f'PCI 大梁高度 GHT ({ght:.0f} cm) 小於上下翼板與斜坡總高 ({flanges_sum:.0f} cm)')
    return allocated, centers_x, exceeds, g_labels, warnings, width_diff


def pci_outline_points(cx: float, deck_bot_y: float, spec: dict, g_h: float) -> list[tuple[float, float]]:
    """PCI 預力 I 梁 12 點多邊形（公尺座標，Y 軸向上）。"""
    gtf = float(spec.get('GTF', 100)) / 100.0
    gbf = float(spec.get('GBF', 55)) / 100.0
    ght = g_h if g_h > 0.2 else float(spec.get('GHT', 170)) / 100.0
    tft = float(spec.get('TFT', 15)) / 100.0
    bft = float(spec.get('BFT', 24)) / 100.0
    gwb = float(spec.get('GWB', 20)) / 100.0
    h1 = float(spec.get('H1', 15)) / 100.0
    h3 = float(spec.get('H3', 21)) / 100.0
    flange_sum = tft + h1 + h3 + bft
    if ght < flange_sum + 0.05:
        ratio = max(0.3, (ght - 0.05) / max(flange_sum, 0.1))
        tft, h1, h3, bft = tft * ratio, h1 * ratio, h3 * ratio, bft * ratio
    pts_rel = [
        (-gtf / 2, 0.0), (gtf / 2, 0.0),
        (gtf / 2, -tft), (gwb / 2, -(tft + h1)),
        (gwb / 2, -(ght - bft - h3)), (gbf / 2, -(ght - bft)),
        (gbf / 2, -ght), (-gbf / 2, -ght),
        (-gbf / 2, -(ght - bft)), (-gwb / 2, -(ght - bft - h3)),
        (-gwb / 2, -(tft + h1)), (-gtf / 2, -tft),
    ]
    return [(cx + dx, deck_bot_y + dy) for dx, dy in pts_rel]


def pci_face_width_m(spec: dict | None) -> float:
    """預力 I 梁裝設橫隔梁處的梁側面寬（m）＝min(GTF, GBF)：Type I 切齊 GTF，Type II～VII 切齊 GBF；無資料回傳 0。"""
    try:
        gtf, gbf = float((spec or {}).get('GTF') or 0), float((spec or {}).get('GBF') or 0)
    except (TypeError, ValueError):
        return 0.0
    vals = [v for v in (gtf, gbf) if v > 0]
    return round(min(vals) / 100.0, 4) if vals else 0.0


def pci_end_edge(spec: dict, g_h: float, depth: float | None = None) -> list[tuple[float, float]]:
    """預力 I 梁端部（端塊）單側輪廓 [(半寬, 自梁頂往下深度)]（m）；depth＝只取到該深度（隔梁底）。

    端塊腹板加厚至 min(GTF, GBF)（標準圖各 Type 端部斷面）：
    - Type II～VII（GTF>GBF）：上翼板 TFT 直下，再沿上翼板原斜率收至 GBF，之後直通梁底；
    - Type I（GTF<GBF）：以 GTF 直下，再沿下翼板原斜率放寬至 GBF，最後為 BFT。
    """
    v = {k: float(spec.get(k) or d) / 100.0 for k, d in (
        ('GTF', 100), ('GBF', 55), ('GHT', 170), ('TFT', 15), ('BFT', 24), ('GWB', 20), ('H1', 15), ('H3', 21))}
    h = g_h if g_h > 0.2 else v['GHT']
    top, bot = v['GTF'] / 2.0, v['GBF'] / 2.0
    web = v['GWB'] / 2.0
    if top >= bot:
        taper = v['H1'] * (top - bot) / max(top - web, 1e-6)
        pts = [(top, 0.0), (top, min(v['TFT'], h)), (bot, min(v['TFT'] + taper, h)), (bot, h)]
    else:
        taper = v['H3'] * (bot - top) / max(bot - web, 1e-6)
        y2 = max(0.0, h - v['BFT'])
        pts = [(top, 0.0), (top, max(0.0, y2 - taper)), (bot, y2), (bot, h)]
    if depth is None or depth >= h:
        return pts
    out = [pts[0]]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y1 <= depth + 1e-9:
            out.append((x1, y1))
            continue
        t = (depth - y0) / max(y1 - y0, 1e-9)
        if t > 0:
            out.append((x0 + (x1 - x0) * t, depth))
        break
    return out


def pci_end_outline_points(cx: float, deck_bot_y: float, spec: dict, g_h: float) -> list[tuple[float, float]]:
    """預力 I 梁端部斷面多邊形（公尺座標，Y 軸向上）；橋台、橋墩處的梁端與隔梁處皆用此斷面。"""
    edge = pci_end_edge(spec, g_h)
    return [(cx + x, deck_bot_y - y) for x, y in edge] + [(cx - x, deck_bot_y - y) for x, y in reversed(edge)]


def girder_pci_spec(sec: 'SectionModel', g: dict) -> dict | None:
    """該支主梁的預力 I 梁規格；非預力 I 梁回傳 None。"""
    if str(g.get('kind') or sec.kind) != KIND_PCI:
        return None
    if sec.is_widened and sec.segments:
        seg = next((sg for sg in sec.segments if sg.index == g.get('segment')), None)
        spec = seg.pci_spec if seg is not None else None
    else:
        spec = sec.pci_spec
    return dict(spec) if spec else None
