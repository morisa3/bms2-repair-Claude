"""橋梁缺失位置標註資料模型（目前針對鋼筋外露修補，計價單位 m²；零 Qt 依賴）。

座標系統規範（統一左下角原點 (0, 0)，單位 m）：
- 平面圖（view = 'plan'，橋面板平面圖 S1～Sn）：
  - X 軸：由左至右（0 ～ 全寬 full_width_m）
  - Y 軸：由下往上沿里程方向（0 ～ 跨長 span_length_m）
  - 定位點：修補框左下角 (x, y)，尺寸 (width, height)，面積 area_m2 = round(width * height, 2)
- 立面圖（view = 'section' 橫斷面圖 / view = 'pier' 橋墩立面圖）：
  - 區分左側／右側（side = 'L' 或 'R'），對應工程標註 xL（距左緣）或 xR（距右緣）
  - Z 軸（y 欄）：由左下角基準面起算向上高度 (m)
  - 定位點：修補框左下角 (x, y)，xL = x，xR = max(0, ref_width - (x + width))
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, replace
from itertools import combinations
from pathlib import Path

from .diaphragm import DeckPlanModel
from .folders import BASIC, atomic_write_json
from .leader_layout import load_leader_line, load_leader_tip

ANNOTATIONS_FILE = 'annotations.json'
REPAIR_TYPE_REBAR = '鋼筋外露修補'
REPAIR_TYPE_CRACK = '混凝土裂縫修補'
REPAIR_TYPE_VEG = '木本植生清除'
REPAIR_TYPE_RAIL = '金屬護欄損傷'
REPAIR_TYPE_CLEAN = '橋面清理'
REPAIR_TYPE_OTHER = '其他修補'
UNIT_M2 = 'm2'
UNIT_M3 = 'm3'
UNIT_M = 'm'
UNIT_EACH = '處'
UNIT_BRIDGE = '座'
VALID_UNITS = (UNIT_M2, UNIT_M3, UNIT_M, UNIT_EACH, UNIT_BRIDGE)

# 缺失標註種類：(計價單位, 簡稱)。裂縫／護欄以標註框長邊為長度 (m)；木本植生每框計 1 處；橋面清理每框計 1 座。
REPAIR_TYPES = {
    REPAIR_TYPE_REBAR: (UNIT_M2, '鋼筋外露'),
    REPAIR_TYPE_CRACK: (UNIT_M, '混凝土裂縫'),
    REPAIR_TYPE_VEG: (UNIT_EACH, '木本植生'),
    REPAIR_TYPE_RAIL: (UNIT_M, '金屬護欄損傷'),
    REPAIR_TYPE_CLEAN: (UNIT_BRIDGE, '橋面清理'),
    REPAIR_TYPE_OTHER: (UNIT_M, '其他損傷'),
}
BUILTIN_REPAIR_TYPES = tuple(REPAIR_TYPES)
UNIT_LABELS = {UNIT_M2: '面積 (m²)', UNIT_M3: '體積 (m³)', UNIT_M: '長度 (m)', UNIT_EACH: '數量 (處)', UNIT_BRIDGE: '全橋 (座)'}
# 長度計價（取框的長邊）：裂縫、金屬護欄、其他損傷（護欄高度不足預設 m，可於備註視窗切換單位）
LENGTH_TYPES = (REPAIR_TYPE_CRACK, REPAIR_TYPE_RAIL, REPAIR_TYPE_OTHER)
# 單件計價（每框計 1 處或 1 座）
COUNT_UNITS = (UNIT_EACH, UNIT_BRIDGE)
# 各種類的預設維修位置（空白＝由圖面構件自動判讀）
DEFAULT_LOCATIONS = {
    REPAIR_TYPE_CLEAN: '橋梁路面',
}
# 各種類的預設劣化類型與維修工法（引線說明用；標註可在備註視窗改寫）
DEFAULT_TEXTS = {
    REPAIR_TYPE_REBAR: ('混凝土剝落鋼筋外露', '混凝土剝落(鋼筋裸露)修補，詳圖ST-9a'),
    REPAIR_TYPE_CRACK: ('混凝土裂縫', '裂縫寬度大於0.3mm修補'),
    REPAIR_TYPE_VEG: ('木本植物生長', '橋面、橋台、橋面板、護欄附生植物清理'),
    REPAIR_TYPE_RAIL: ('金屬護欄損傷', '金屬護欄損傷修復(更換)'),
    REPAIR_TYPE_CLEAN: ('橋面與伸縮縫積土、兩側排水孔阻塞', '橋面、橋台、護欄洩水孔泥沙及伸縮縫清理'),
    REPAIR_TYPE_OTHER: ('橋護欄高度不足', '既有橋護欄鋼管加高，詳圖ST-5c'),
}
# 各種類可選預設維修工法清單（備註視窗快速下拉套用，仍可自由修改）
DEFAULT_METHOD_OPTIONS = {
    REPAIR_TYPE_REBAR: (
        '混凝土剝落(鋼筋裸露)修補，詳圖ST-9a',
        'UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b',
    ),
    REPAIR_TYPE_CRACK: (
        '裂縫寬度大於0.3mm修補',
    ),
    REPAIR_TYPE_VEG: (
        '橋面、橋台、橋面板、護欄附生植物清理',
    ),
    REPAIR_TYPE_RAIL: (
        '金屬護欄損傷修復(更換)',
    ),
    REPAIR_TYPE_CLEAN: (
        '橋面、橋台、護欄洩水孔泥沙及伸縮縫清理',
    ),
    REPAIR_TYPE_OTHER: (
        '既有橋護欄鋼管加高，詳圖ST-5c',
        '紐澤西護欄(Type-A)重作+鋼管加高，詳圖ST-1、ST-5b',
        '紐澤西護欄(Type-B)重作+鋼管加高，詳圖ST-1、ST-5a',
        '金屬橋欄杆，鋼管(雙管)加高',
        '紐澤西式護欄(TYPE-A)重作，詳圖ST-1',
        '紐澤西式護欄(TYPE-B)重作，詳圖ST-1',
    ),
}
# 使用者自訂預設工法（設定檔 method_options；{種類: [工法…]}，第一項＝新標註的預設工法）
_USER_METHOD_OPTIONS: dict[str, list[str]] = {}
_USER_DETERIORATIONS: dict[str, list[str]] = {}      # 自訂劣化類型文字 {種類: [文字…]}，第一項＝預設
_USER_TYPES: list[str] = []                          # 使用者自訂樣態的鍵（設定檔 repair_types）
_FILE_TYPES: list[str] = []                          # 標註檔帶入、本機設定沒有的自訂樣態


def _define_type(key: str, name: str, unit: str, det: str = '', meth: str = '') -> None:
    REPAIR_TYPES[key] = (unit if unit in VALID_UNITS else UNIT_M2, name or key)
    DEFAULT_TEXTS[key] = (det or name or key, meth)


def set_user_repair_options(types, deteriorations: dict | None, methods: dict | None) -> tuple[list[dict], dict, dict]:
    """套用使用者的自訂樣態、劣化類型文字與維修工法；回傳整理後的內容（供存回設定檔）。

    移除的自訂樣態只從選單消失，定義保留到程式結束，已標註的缺失不會變成其他種類。
    """
    clean: list[dict] = []
    for t in types if isinstance(types, (list, tuple)) else ():
        key = str(t.get('key') or '').strip() if isinstance(t, dict) else ''
        if not key or key in BUILTIN_REPAIR_TYPES or any(c['key'] == key for c in clean):
            continue
        unit = t.get('unit') if t.get('unit') in VALID_UNITS else UNIT_M2
        name = str(t.get('name') or key).strip()
        clean.append({'key': key, 'name': name, 'unit': unit})
        _define_type(key, name, unit)
    _USER_TYPES[:] = [c['key'] for c in clean]
    _FILE_TYPES.clear()
    dets = {}
    for key, vals in (deteriorations or {}).items():
        items = list(dict.fromkeys(str(v).strip() for v in vals if str(v or '').strip())) if isinstance(vals, (list, tuple)) else []
        if items and key in REPAIR_TYPES:
            dets[key] = items
    _USER_DETERIORATIONS.clear()
    _USER_DETERIORATIONS.update(dets)
    return clean, {k: list(v) for k, v in dets.items()}, set_user_method_options(methods)


def menu_repair_types() -> list[tuple[str, str, str]]:
    """樣態選單 [(種類, 計價單位, 名稱)]：內建、使用者自訂、標註檔帶入的樣態。"""
    return [(k, *REPAIR_TYPES[k]) for k in (*BUILTIN_REPAIR_TYPES, *_USER_TYPES, *_FILE_TYPES)]


def deterioration_options(repair_type: str) -> tuple[str, ...]:
    """此種類可選的劣化類型文字（使用者自訂優先）；第一項＝預設。"""
    rtype = normalize_repair_type(repair_type)
    return tuple(_USER_DETERIORATIONS.get(rtype) or builtin_deteriorations(rtype))


def builtin_deteriorations(repair_type: str) -> tuple[str, ...]:
    det = DEFAULT_TEXTS.get(normalize_repair_type(repair_type), ('', ''))[0]
    return (det,) if det else ()


def default_deterioration(repair_type: str) -> str:
    return next(iter(deterioration_options(repair_type)), '')


def _type_definition(key: str) -> dict:
    """自訂樣態的定義，隨標註存檔；換電腦或設定遺失時仍能還原名稱、單位與文字。"""
    if key not in REPAIR_TYPES or key in BUILTIN_REPAIR_TYPES:
        return {}
    unit, name = REPAIR_TYPES[key]
    return {'repair_type_def': {'name': name, 'unit': unit, 'deterioration': default_deterioration(key), 'method': default_method(key)}}


def _load_type_definition(raw: dict) -> None:
    key, d = str(raw.get('repair_type') or '').strip(), raw.get('repair_type_def')
    if key and key not in REPAIR_TYPES and isinstance(d, dict):
        _define_type(key, str(d.get('name') or key), str(d.get('unit') or ''), str(d.get('deterioration') or ''), str(d.get('method') or ''))
        _FILE_TYPES.append(key)


def set_user_method_options(data: dict | None) -> dict[str, list[str]]:
    """套用使用者自訂預設工法清單（空清單或未知種類略過＝沿用內建）。回傳整理後的內容（供存回設定檔）。"""
    clean: dict[str, list[str]] = {}
    for key, vals in (data or {}).items():
        if key not in REPAIR_TYPES or not isinstance(vals, (list, tuple)):
            continue
        items = [str(v).strip() for v in vals if str(v or '').strip()]
        items = list(dict.fromkeys(items))
        if items:
            clean[key] = items
    _USER_METHOD_OPTIONS.clear()
    _USER_METHOD_OPTIONS.update(clean)
    return {k: list(v) for k, v in clean.items()}


def user_method_options() -> dict[str, list[str]]:
    return {k: list(v) for k, v in _USER_METHOD_OPTIONS.items()}


def method_options(repair_type: str) -> tuple[str, ...]:
    """此種類可選的預設維修工法（使用者自訂優先，否則內建）。"""
    rtype = normalize_repair_type(repair_type)
    user = _USER_METHOD_OPTIONS.get(rtype)
    if user:
        return tuple(user)
    return tuple(DEFAULT_METHOD_OPTIONS.get(rtype, ()))


def builtin_method_options(repair_type: str) -> tuple[str, ...]:
    rtype = normalize_repair_type(repair_type)
    opts = tuple(DEFAULT_METHOD_OPTIONS.get(rtype, ()))
    base = DEFAULT_TEXTS.get(rtype, ('', ''))[1]
    return opts if opts else ((base,) if base else ())


def default_method(repair_type: str) -> str:
    """此種類的預設維修工法（工法欄空白的標註以此顯示與出圖）。"""
    rtype = normalize_repair_type(repair_type)
    user = _USER_METHOD_OPTIONS.get(rtype)
    if user:
        return user[0]
    return DEFAULT_TEXTS.get(rtype, ('', ''))[1]


def method_short(method: str) -> str:
    """數量統計用的工法簡稱：去掉「，詳圖ST-9a」等附註與換行。"""
    txt = ' '.join(str(method or '').split())
    for sep in ('，詳', ',詳', '(詳', '（詳'):
        if sep in txt:
            txt = txt.split(sep)[0]
    return txt.strip() or '（未填工法）'


_TYPE_ALIASES = {'鋼筋外露': REPAIR_TYPE_REBAR, '混凝土裂縫': REPAIR_TYPE_CRACK, '裂縫': REPAIR_TYPE_CRACK,
                 '木本植生': REPAIR_TYPE_VEG, '植生': REPAIR_TYPE_VEG, '金屬護欄': REPAIR_TYPE_RAIL,
                 '護欄損傷': REPAIR_TYPE_RAIL, '橋面清理': REPAIR_TYPE_CLEAN, '積土': REPAIR_TYPE_CLEAN,
                 '排水孔阻塞': REPAIR_TYPE_CLEAN, '洩水孔': REPAIR_TYPE_CLEAN,
                 '其他損傷': REPAIR_TYPE_OTHER, '其他': REPAIR_TYPE_OTHER}


def normalize_repair_type(raw) -> str:
    s = str(raw or '').strip()
    if s in REPAIR_TYPES:
        return s
    for key, val in _TYPE_ALIASES.items():
        if key in s:
            return val
    return REPAIR_TYPE_REBAR


def unit_of(repair_type: str) -> str:
    return REPAIR_TYPES[normalize_repair_type(repair_type)][0]


def short_name(repair_type: str) -> str:
    return REPAIR_TYPES[normalize_repair_type(repair_type)][1]


def format_quantity(qty: float, unit: str) -> str:
    if unit == UNIT_M2:
        return f'{qty:.2f}m²'
    if unit == UNIT_M3:
        return f'{round_volume(qty):.2f}m³'
    if unit == UNIT_M:
        return f'L={qty:.2f}m'
    if unit == UNIT_BRIDGE:
        return f'{int(round(qty))}座'
    return f'{int(round(qty))}處'

VIEW_PLAN = 'plan'
VIEW_PLAN_UPPER = 'plan_upper'
VIEW_SECTION = 'section'
VIEW_PIER = 'pier'                 # 橋墩立面圖正面（由前一座支承看向本墩；舊資料皆屬正面）
VIEW_PIER_BACK = 'pier_back'       # 橋墩立面圖背面（由後一座支承看向本墩，左右相反）
VIEW_PIER_LEFT = 'pier_left'       # 橋墩側視圖（順橋向）：由橋左側看，圖左＝A2 方向
VIEW_PIER_RIGHT = 'pier_right'     # 由橋右側看，圖左＝A1 方向
PIER_SIDE_VIEWS = (VIEW_PIER_LEFT, VIEW_PIER_RIGHT)
PIER_VIEWS = (VIEW_PIER, VIEW_PIER_BACK) + PIER_SIDE_VIEWS
PIER_FACES = {'front': VIEW_PIER, 'back': VIEW_PIER_BACK, 'left': VIEW_PIER_LEFT, 'right': VIEW_PIER_RIGHT}
VIEW_SIDE_LEFT = 'side_left'
VIEW_SIDE_RIGHT = 'side_right'
RAIL_INNER = '護欄內側'      # 側視圖的輸出分組：護欄內側視圖（從車道往外看，只畫上構）
PLAN_VIEWS = (VIEW_PLAN, VIEW_PLAN_UPPER)
ELEVATION_VIEWS = (VIEW_SECTION, *PIER_VIEWS, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT)
VALID_VIEWS = (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, *PIER_VIEWS, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT)

_REBAR_KEYWORDS = ('鋼筋外露', '保護層剝落', '鋼筋銹蝕', '鋼筋鏽蝕', '鋼筋裸露', '混凝土剝落')
_CRACK_KEYWORDS = ('裂縫', '龜裂', '裂紋')
_VEG_KEYWORDS = ('木本植生', '植生', '樹木', '雜木', '植物')
_CLEAN_KEYWORDS = ('積土', '淤積', '排水孔阻塞', '洩水孔', '排水孔', '泥沙', '橋面清理')
_RAIL_COMPONENTS = ('護欄', '欄杆')
_RAIL_KEYWORDS = ('金屬', '鋼管', '鋼製', '鋁', '鐵', '損傷', '變形', '撞損', '撞擊', '斷裂', '缺損', '脫落', '鏽', '銹',
                  '腐蝕', '彎曲', '鬆動')
_SIZE_2D_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(cm|m)?\s*[xX×*＊]\s*(\d+(?:\.\d+)?)\s*(cm|m)?',
    re.IGNORECASE,
)
_SIZE_3D_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(cm|m)?\s*[xX×*＊]\s*(\d+(?:\.\d+)?)\s*(cm|m)?\s*[xX×*＊]\s*(\d+(?:\.\d+)?)\s*(cm|m)?',
    re.IGNORECASE,
)
_DEPTH_RE = re.compile(r'(?:深度|深|厚度|厚|[dD]\s*=)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(cm|mm|m)?', re.IGNORECASE)
_AREA_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(?:m2|m²|平方公尺|㎡)', re.IGNORECASE)


def _round2(v: float) -> float:
    return round(float(v), 2)


def _round3(v: float) -> float:
    return round(float(v), 3)


def round_volume(v: float) -> float:
    """體積取 2 位小數（四捨五入，0.125→0.13）；多筆合計請先以未取位值加總後再呼叫。"""
    from decimal import ROUND_HALF_UP, Decimal
    return float(Decimal(repr(round(float(v), 9))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def snap_val(v: float, step: float = 0.05) -> float:
    if step <= 0:
        return _round2(v)
    return _round2(round(float(v) / step) * step)


def parse_size_from_text(text: str | None) -> tuple[float, float] | None:
    """從檢測備註（例 '1.2m*0.8m'、'80cm×50cm'、'0.64m2'）解析初始修補寬高 (w_m, h_m)。"""
    s = str(text or '').strip()
    if not s:
        return None
    m = _SIZE_2D_RE.search(s)
    if m:
        w = float(m.group(1))
        u1 = (m.group(2) or '').lower()
        h = float(m.group(3))
        u2 = (m.group(4) or '').lower()
        if u1 == 'cm' or (not u1 and u2 == 'cm'):
            w /= 100.0
        if u2 == 'cm' or (not u2 and u1 == 'cm'):
            h /= 100.0
        if 0.05 <= w <= 50.0 and 0.05 <= h <= 50.0:
            return _round2(w), _round2(h)
    ma = _AREA_RE.search(s)
    if ma:
        area = float(ma.group(1))
        if 0.01 <= area <= 200.0:
            side = _round2(area ** 0.5)
            return max(0.1, side), max(0.1, _round2(area / max(0.1, side)))
    return None


def parse_depth_from_text(text: str | None) -> float:
    """從檢測備註解析修補深度 (m)：'1.2m*0.8m*5cm' 取第三項、'深5cm'／'厚度 0.05m'／'D=3cm'；無則回傳 0。

    「深／厚」未寫單位的數值：≥ 1 視為 cm（例 '深5'），< 1 視為 m（例 '0.05'）。深度限 0.5cm～1.5m。
    """
    s = str(text or '').strip()
    if not s:
        return 0.0
    m3 = _SIZE_3D_RE.search(s)
    if m3:
        # 三項尺寸未寫單位時沿用前兩項單位，皆未寫視為 m（與 parse_size_from_text 一致）
        val, unit = float(m3.group(5)), (m3.group(6) or m3.group(4) or m3.group(2) or 'm').lower()
    else:
        md = _DEPTH_RE.search(s)
        if not md:
            return 0.0
        val, unit = float(md.group(1)), (md.group(2) or '').lower()
    if unit == 'mm':
        val /= 1000.0
    elif unit == 'cm' or (not unit and val >= 1.0):
        val /= 100.0
    return _round3(val) if 0.005 <= val <= 1.5 else 0.0


@dataclass
class DefectAnnotation:
    """單筆缺失修補位置標註（預設針對鋼筋外露修補 m²）。"""

    id: str
    view: str = VIEW_PLAN                 # 'plan' | 'section' | 'pier'
    span_index: int = 1                   # 平面圖跨號 S1..Sn；橋墩圖為 P1..Pn-1
    x: float = 1.0                        # 左下角 X (m)
    y: float = 1.0                        # 左下角 Y (平面) 或 Z (立面) (m)
    width: float = 1.0                    # 修補寬度 W (m)
    height: float = 0.6                   # 修補長度/高度 H (m)
    side: str = ''                        # 立面左右側：'L'(xL) | 'R'(xR) | ''(平面不使用)
    target_no: str = ''                   # 對應 repair_targets 編號（例 'No.1'）
    der_id: str = ''                      # 對應 BMS2 劣化 ID
    component_code: str = ''              # 自動或手動對應構件編碼（例 '1S1-2', '1G2', 'P1'）
    repair_type: str = REPAIR_TYPE_REBAR
    unit: str = ''
    note: str = ''
    # 引線說明（空白＝依種類預設）：維修位置／劣化類型／維修工法
    location_auto: str = ''               # 維修位置只是自動文字加斷句時，記下當時的自動文字（去空白）；位置變動後改用新的自動文字
    location_text: str = ''
    deterioration: str = ''
    method: str = ''
    output_group: str = ''                # 輸出圖面分組（同一張圖可依分組重複出圖；空白＝預設圖面）
    wrap_left_m: float = 0.0              # 平面圖 90° 轉折：左側面高度（m，例 主梁側面 H、懸臂端面 h）；橫隔梁＝正面（面向 A1）
    wrap_right_m: float = 0.0             # 平面圖 90° 轉折：右側面高度（m）；橫隔梁＝背面（面向 A2）
    dim_h_pos: str = 'below'              # 水平位置尺寸線：'below' | 'above'
    dim_v_pos: str = 'left'               # 垂直位置尺寸線：'left' | 'right'
    leader_group: str = ''                # 引線合併群組 ID（相同 ID 共用一條引線；空白時依 target_no 合併）
    leader_side: str = ''                 # 引線文字方向：''/right | left | top | bottom | center（橋面清理預設 center）
    leader_dx: float = 0.0                # 引線文字額外水平偏移 (m)
    leader_dy: float = 0.0                # 引線文字額外垂直偏移 (m)
    leader_h: dict = field(default_factory=dict)          # 橫式平面圖的文字與尺寸線位置（見 core/leader_layout.py）
    callout_loc: dict = field(default_factory=dict)       # 整則引線的維修位置（含側面缺失的群組在備註視窗編修過）；見 callouts.group_location_text
    leader_line: dict = field(default_factory=dict)       # 手動調整過的引線位置（見 core/leader_layout.py）；空＝自動
    leader_tip: str = ''                  # 引線在缺失端的符號 'dot'／'arrow'；空白＝用整座橋的設定
    leader_ok: list[str] | None = field(default_factory=list)   # 文字位置已排好的方向 'v'／'h'；None＝舊檔未歸類
    photo_refs: list[str] = field(default_factory=list)  # 備註彈窗明確帶入之照片檔名／標題（優先對應照片 No.x）
    depth_m: float = 0.0                  # 修補深度／厚度 (m)；> 0 時計算體積 V＝面積×深度（m³）
    # 點選構件帶入：構件實際面積（梯形隔梁、主梁底面扣 B2＋側面全長）；標註框被移動／縮放後自動失效改回框面積
    area_override_m2: float = 0.0
    area_formula: str = ''                # 單處尺寸算式（例 (1.1m+0.3m)/2*1m）
    shape_box: list[float] = field(default_factory=list)       # 帶入時的 [x, y, w, h, 左轉折, 右轉折]
    shape_poly: list[list[float]] = field(default_factory=list)  # 構件外形（世界座標，供畫面／DXF 繪製梯形）
    # 以下不存檔，只在繪圖時使用
    from_side: bool = False               # 側視圖標註投影到平面圖：只寫引線說明，不畫範圍
    loc_override: str = ''                # 已依跨長換算的維修位置代碼（例 3G1-20L）

    def __post_init__(self) -> None:
        if self.unit not in VALID_UNITS:
            self.unit = unit_of(normalize_repair_type(self.repair_type))

    @property
    def unfolded_width(self) -> float:
        """展開寬度：平面圖寬度＋左右 90° 轉折側面高（例 主梁底寬＋兩側 H）；橫隔梁轉折沿橋長方向，不計入寬。"""
        if self.view not in PLAN_VIEWS or self.is_diaphragm:
            return max(0.0, self.width)
        return max(0.0, self.width) + max(0.0, self.wrap_left_m) + max(0.0, self.wrap_right_m)

    @property
    def is_diaphragm(self) -> bool:
        """平面圖橫隔梁標註：90° 轉折為正面／背面（沿橋長方向），不是左／右側面。"""
        return self.view == VIEW_PLAN and bool(_DIAPHRAGM_CODE_RE.match(str(self.component_code or '').strip()))

    @property
    def unfolded_height(self) -> float:
        """展開長度：橫隔梁＝底寬＋正面＋背面；其他構件＝標註長。"""
        h = max(0.0, self.height)
        return h + max(0.0, self.wrap_left_m) + max(0.0, self.wrap_right_m) if self.is_diaphragm else h

    def current_shape_signature(self) -> list[float]:
        return [_round2(v) for v in (self.x, self.y, self.width, self.height, self.wrap_left_m, self.wrap_right_m)]

    @property
    def shape_valid(self) -> bool:
        """點選構件帶入的面積是否仍有效（標註框未被移動、縮放或改轉折）。"""
        if self.area_override_m2 <= 0 or len(self.shape_box) != 6:
            return False
        return all(abs(a - b) <= 0.006 for a, b in zip(self.shape_box, self.current_shape_signature()))

    @property
    def raw_area(self) -> float:
        if self.shape_valid:
            return float(self.area_override_m2)
        return self.unfolded_width * self.unfolded_height

    @property
    def area_m2(self) -> float:
        return _round2(self.raw_area)

    def location_code(self, span_length_m: float = 0.0) -> str:
        """主梁沿跨長位置代碼：自背牆端（Y=0）起算，例 1G1-3~5；單側面（側視圖 L／R）寫 1G1-3L~5L。

        右側視圖的 x 由 A2 端量起，給 span_length_m（跨長）時換算成與平面圖相同、由 A1 端起算的里程。

        平面圖（含設定 90° 轉折）以底面範圍為主；側視圖指定主梁時依左／右側加 L／R。非主梁回傳空字串。
        """
        if self.loc_override:
            return self.loc_override
        code = str(self.component_code or '').strip()
        if not _GIRDER_CODE_RE.match(code):
            return ''
        if self.view == VIEW_PLAN:
            return f'{code}-{_num_txt(self.y)}~{_num_txt(self.y + self.height)}'
        elif self.view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            a, b = self.x, self.x + self.width
            if self.view == VIEW_SIDE_LEFT:
                return girder_side_location(code, a, b, 'L')
            if span_length_m > 0:
                a, b = _round2(span_length_m - b), _round2(span_length_m - a)
            return girder_side_location(code, a, b, 'R')
        return ''

    @property
    def volume_m3(self) -> float:
        """修補體積 V＝展開寬×長×深度（m³，四捨五入取 2 位小數）；未填深度為 0。"""
        return round_volume(self.volume_raw)

    @property
    def volume_raw(self) -> float:
        """未四捨五入之體積（合計時先加總再取位，避免逐筆進位累積誤差）。"""
        return self.raw_area * max(0.0, self.depth_m)

    @property
    def needs_size_dims(self) -> bool:
        """是否標註範圍寬／高尺寸：橋面清理（全橋）一律不標；以「處／座」計數者（例 木本植生）只需標位置與說明。"""
        if normalize_repair_type(self.repair_type) == REPAIR_TYPE_CLEAN:
            return False
        unit = self.unit if self.unit in VALID_UNITS else unit_of(self.repair_type)
        return unit not in COUNT_UNITS

    @property
    def custom_location(self) -> str:
        """使用者自訂的維修位置；只是自動文字加斷句者不算自訂（回傳空字串）。"""
        txt = self.location_text.strip()
        return '' if self.location_auto and squash(txt) == self.location_auto else txt

    @property
    def custom_location_raw(self) -> str:
        """自訂的維修位置，含開頭斷句。"""
        return trim_location(self.location_text) if self.custom_location else ''

    def texts(self) -> tuple[str, str]:
        """引線說明的 (劣化類型, 維修工法)：有自訂用自訂，否則依種類預設。"""
        rtype = normalize_repair_type(self.repair_type)
        det = default_deterioration(rtype)
        return (self.deterioration.strip() or det, self.method.strip() or default_method(rtype))

    @property
    def quantity(self) -> float:
        """計價數量：依 self.unit 計算（m²＝面積；m³＝體積；m＝框長邊長度；處／座＝1）。"""
        unit = self.unit if self.unit in VALID_UNITS else unit_of(self.repair_type)
        if unit == UNIT_M3:
            return self.volume_m3
        if unit == UNIT_M:
            return _round2(max(self.width, self.height))
        if unit in COUNT_UNITS:
            return 1.0
        return self.area_m2

    def quantity_text(self) -> str:
        unit = self.unit if self.unit in VALID_UNITS else unit_of(self.repair_type)
        return format_quantity(self.quantity, unit)

    def quantity_detail_text(self) -> str:
        """畫面即時顯示：計價數量，有填深度且未以 m³ 計價時附體積（例 0.25m²，V=0.013m³）。"""
        txt = self.quantity_text()
        if self.depth_m > 0 and self.unit != UNIT_M3:
            txt += f'，V={format_quantity(self.volume_m3, UNIT_M3)}'
        return txt

    def x_left_m(self) -> float:
        return _round2(self.x)

    def x_right_m(self, ref_width_m: float) -> float:
        return _round2(float(ref_width_m) - (self.x + self.width))

    def resolved_side(self, ref_width_m: float) -> str:
        """立面左右側：若已明確指定 'L'/'R' 則尊重之，否則依修補框中心相對於全寬中心自動判讀。"""
        if self.side in ('L', 'R'):
            return self.side
        cx = self.x + self.width / 2.0
        return 'L' if cx <= float(ref_width_m) / 2.0 else 'R'

    def update_auto_side(self, ref_width_m: float) -> str:
        """拖動立面／側視標註後依目前中心自動更新左側 (L) 或右側 (R)。"""
        if self.view in ELEVATION_VIEWS:
            cx = self.x + self.width / 2.0
            self.side = 'L' if cx <= float(ref_width_m) / 2.0 else 'R'
        else:
            self.side = ''
        return self.side

    def position_tag(self, ref_width_m: float) -> str:
        """工程圖面與清單用定位字串（平面：X/Y；立面／側視：xL/xR 與 Z）。"""
        if self.view in PLAN_VIEWS:
            return f'X={self.x:.2f}m, Y={self.y:.2f}m'
        sd = self.resolved_side(ref_width_m)
        if sd == 'R':
            return f'xR={self.x_right_m(ref_width_m):.2f}m, Z={self.y:.2f}m'
        return f'xL={self.x_left_m():.2f}m, Z={self.y:.2f}m'

    def short_label(self) -> str:
        prefix = self.target_no or self.component_code or self.id
        if normalize_repair_type(self.repair_type) == REPAIR_TYPE_REBAR:
            return f'{prefix} ({self.quantity_text()})'
        return f'{prefix} {short_name(self.repair_type)} ({self.quantity_text()})'

    def to_cad_dict(self, ref_width_m: float = 0.0) -> dict:
        is_elev = self.view in ELEVATION_VIEWS
        sd = self.resolved_side(ref_width_m) if is_elev else ''
        return {
            'id': self.id,
            'target_no': self.target_no,
            'der_id': self.der_id,
            'repair_type': self.repair_type,
            **_type_definition(self.repair_type),
            'unit': self.unit,
            'view': self.view,
            'span_index': int(self.span_index),
            'span_or_pier': f'P{self.span_index}' if self.view in PIER_VIEWS else f'S{self.span_index}',
            'component_code': self.component_code,
            'origin': 'bottom_left',
            'coord_mode': 'xLR_z' if is_elev else 'xy',
            'side': sd,
            'x': _round2(self.x),
            'y': _round2(self.y),
            'xL': self.x_left_m() if is_elev else None,
            'xR': self.x_right_m(ref_width_m) if (is_elev and ref_width_m > 0) else None,
            'z': _round2(self.y) if is_elev else None,
            'width': _round2(self.width),
            'height': _round2(self.height),
            'area_m2': self.area_m2,
            'depth_m': _round3(self.depth_m),
            'volume_m3': self.volume_m3,
            'quantity': self.quantity,
            'quantity_unit': self.unit,
            'note': self.note,
            'location_text': self.location_text,
            'location_auto': self.location_auto,
            'deterioration': self.deterioration,
            'method': self.method,
            'output_group': self.output_group,
            'wrap_left_m': _round2(self.wrap_left_m),
            'wrap_right_m': _round2(self.wrap_right_m),
            'dim_h_pos': self.dim_h_pos,
            'dim_v_pos': self.dim_v_pos,
            'leader_group': self.leader_group,
            'leader_side': self.leader_side,
            'leader_dx': _round2(self.leader_dx),
            'leader_dy': _round2(self.leader_dy),
            'leader_h': dict(self.leader_h),
            **({'callout_loc': dict(self.callout_loc)} if self.callout_loc else {}),
            **({'leader_line': dict(self.leader_line)} if self.leader_line else {}),      # 沒調整就不寫，舊圖不會被判為需重新匯出
            **({'leader_tip': self.leader_tip} if self.leader_tip else {}),
            'leader_ok': None if self.leader_ok is None else list(self.leader_ok),
            'photo_refs': list(self.photo_refs or ()),
            'area_override_m2': round(float(self.area_override_m2), 4),
            'area_formula': self.area_formula,
            'shape_box': [float(v) for v in self.shape_box],
            'shape_poly': [[float(a), float(b)] for a, b in self.shape_poly],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'DefectAnnotation':
        view = str(raw.get('view') or VIEW_PLAN)
        if view not in VALID_VIEWS:
            view = VIEW_PLAN
        _load_type_definition(raw)
        return cls(
            id=str(raw.get('id') or 'ann_001'),
            view=view,
            span_index=max(1, int(raw.get('span_index') or 1)),
            x=_round2(float(raw.get('x') or 0.0)),
            y=_round2(float(raw.get('y') if raw.get('y') is not None else (raw.get('z') or 0.0))),
            width=max(0.10, _round2(float(raw.get('width') or 1.0))),
            height=max(0.10, _round2(float(raw.get('height') or 0.6))),
            side=str(raw.get('side') or '') if view in ELEVATION_VIEWS else '',
            target_no=str(raw.get('target_no') or ''),
            der_id=str(raw.get('der_id') or ''),
            component_code=str(raw.get('component_code') or ''),
            repair_type=normalize_repair_type(raw.get('repair_type')),
            unit=(
                str(raw.get('unit') or raw.get('quantity_unit') or '')
                if str(raw.get('unit') or raw.get('quantity_unit') or '') in VALID_UNITS
                else unit_of(normalize_repair_type(raw.get('repair_type')))
            ),
            note=str(raw.get('note') or ''),
            location_text=str(raw.get('location_text') or ''),
            location_auto=str(raw.get('location_auto') or ''),
            deterioration=str(raw.get('deterioration') or ''),
            method=str(raw.get('method') or ''),
            output_group=_load_output_group(view, raw.get('output_group')),
            wrap_left_m=max(0.0, _round2(_float(raw.get('wrap_left_m')))),
            wrap_right_m=max(0.0, _round2(_float(raw.get('wrap_right_m')))),
            dim_h_pos='above' if raw.get('dim_h_pos') == 'above' else 'below',
            dim_v_pos='right' if raw.get('dim_v_pos') == 'right' else 'left',
            leader_group=str(raw.get('leader_group') or '').strip(),
            leader_side=str(raw.get('leader_side') or '').strip(),
            leader_dx=_round2(_float(raw.get('leader_dx'))),
            leader_dy=_round2(_float(raw.get('leader_dy'))),
            leader_h=_load_leader_h(raw.get('leader_h')),
            callout_loc=_load_callout_loc(raw.get('callout_loc')),
            leader_line=load_leader_line(raw.get('leader_line')),
            leader_tip=load_leader_tip(raw.get('leader_tip')),
            leader_ok=[f for f in raw['leader_ok'] if f in ('v', 'h')] if isinstance(raw.get('leader_ok'), list) else None,
            photo_refs=[str(x).strip() for x in (raw.get('photo_refs') or ()) if str(x).strip()],
            depth_m=max(0.0, _round3(_float(raw.get('depth_m')))),
            area_override_m2=max(0.0, _float(raw.get('area_override_m2'))),
            area_formula=str(raw.get('area_formula') or ''),
            shape_box=[_float(v) for v in (raw.get('shape_box') or [])][:6],
            shape_poly=[[_float(pt[0]), _float(pt[1])] for pt in (raw.get('shape_poly') or [])
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2],
        )


def _load_callout_loc(raw) -> dict:
    """整則引線的維修位置：{text 文字, base 編修當時的自動文字（去空白）, ids 與 codes 當時的標註與位置}。"""
    if not isinstance(raw, dict) or not str(raw.get('text') or '').strip():
        return {}
    return {'text': str(raw['text']), 'base': str(raw.get('base') or ''),
            **{k: [str(v) for v in raw[k]] if isinstance(raw.get(k), list) else [] for k in ('ids', 'codes')}}


def _load_leader_h(raw) -> dict:
    """橫式平面圖的文字位置：只收已知欄位。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {k: str(raw[k]) for k, ok in (('side', ('right', 'left', 'top', 'bottom', 'center')), ('dim_h', ('below', 'above')),
                                        ('dim_v', ('left', 'right'))) if raw.get(k) in ok}
    out.update({k: _round2(_float(raw[k])) for k in ('dx', 'dy') if raw.get(k)})
    return out


def trim_location(text: str) -> str:
    """維修位置文字去頭尾空白，但保留開頭的斷句（「維修位置:」後另起一行）。"""
    raw = str(text or '')
    t = raw.strip()
    return f'\n{t}' if t and '\n' in raw[:len(raw) - len(raw.lstrip())] else t


def squash(text: str) -> str:
    """去除所有空白與換行（比對文字內容是否相同，不計斷句）。"""
    return re.sub(r'\s+', '', str(text or ''))


_GIRDER_CODE_RE = re.compile(r'^\d+G\d+$')
_DECK_EDGE_CODE_RE = re.compile(r'^S\d+-[LR]$')


def girder_side_location(code: str, a: float, b: float, suffix: str) -> str:
    """主梁側面位置：3G1-4L~6L；範圍短於 1m 且兩端四捨五入為同一公尺時寫單點 3G1-20L。"""
    whole = math.floor(a + 0.5)
    if b - a < 1.0 - 1e-6 and whole == math.floor(b + 0.5):
        return f'{code}-{whole}{suffix}'
    return f'{code}-{_num_txt(a)}{suffix}~{_num_txt(b)}{suffix}'
_DIAPHRAGM_CODE_RE = re.compile(r'^\d+D\d+')
SECTION_ABUT_GROUPS = ('A1', 'A2')     # 橫斷面（顯示橋台）A1／A2 各自獨立圖面的輸出分組


def _num_txt(v: float) -> str:
    """位置代碼數字：去尾零（3、2.5、12.35）。"""
    return f'{round(float(v), 2):.2f}'.rstrip('0').rstrip('.')


_PLAN_PAGE_RE = re.compile(r'^圖面\d+$')


def is_plan_page_group(group: str) -> bool:
    """舊版平面圖「新增圖面」的分組名稱（圖面2、圖面3…）；v4.60 起改為固定的構件圖面，載入時併回。"""
    return bool(_PLAN_PAGE_RE.match(str(group or '').strip()))


def _load_output_group(view: str, raw) -> str:
    g = str(raw or '').strip()
    return '' if view in PLAN_VIEWS and is_plan_page_group(g) else g


PART_GIRDER, PART_DIAPHRAGM, PART_SLAB = '主梁', '橫隔梁', '橋面板'
PART_TOP_SLAB, PART_BOTTOM_SLAB = '頂板', '底板'
PLAN_PARTS = (PART_GIRDER, PART_DIAPHRAGM, PART_SLAB, PART_TOP_SLAB, PART_BOTTOM_SLAB)


def plan_parts_for(sec, plan_model=None) -> list[str]:
    """下構平面圖可單獨出圖的構件（依基本資料）：箱涵＝頂板、底板；實心板梁＝沒有（只有橋面板一張）。"""
    if sec.is_culvert:
        return [PART_TOP_SLAB, PART_BOTTOM_SLAB]
    if sec.is_slab_like:
        return []
    has_dia = plan_model is None or bool(plan_model.diaphragms)
    return [PART_GIRDER] + ([PART_DIAPHRAGM] if has_dia else []) + [PART_SLAB]


def plan_part_pairs(parts) -> list[str]:
    """下構平面圖可兩兩合併的構件圖面（主梁＋橫隔梁…）；只有兩種構件時合併即為下構總圖，不另列。"""
    return ['＋'.join(p) for p in combinations(parts, 2)] if len(parts) > 2 else []


def plan_group_parts(group: str) -> tuple[str, ...]:
    """構件圖面（單一或合併）包含的構件；其他輸出分組為空。"""
    parts = tuple(str(group or '').split('＋'))
    return parts if all(p in PLAN_PARTS for p in parts) else ()


def plan_lower_text(parts) -> str:
    """下構平面圖內容文字：主梁＋隔梁＋橋面板／橋面板／頂板＋底板。"""
    return '＋'.join('隔梁' if p == PART_DIAPHRAGM else p for p in parts) or PART_SLAB


ABUT_GROUPS = ('A1橋台', 'A2橋台')      # 橋台缺失的輸出分組（橋台本體、橋台的防落與支承、靠橋台的端隔梁）
_ABUT_CODE_RE = re.compile(r'^(A[12])(橋台|防落|支承)')


def abut_group_of(ann, plan_model=None) -> str:
    """標註所屬的橋台分組：A1橋台／A2橋台；不屬於橋台者為空字串。端隔梁需有該跨平面模型才能判斷是否靠橋台。"""
    code = str(getattr(ann, 'component_code', '') or '').strip()
    m = _ABUT_CODE_RE.match(code)
    if m:
        return f'{m[1]}橋台'
    if ann.view != VIEW_PLAN or plan_model is None or not _DIAPHRAGM_CODE_RE.match(code) or ann.span_index != plan_model.span_index:
        return ''
    d = next((d for d in plan_model.diaphragms or [] if d.code == code and d.is_end), None)
    if d is None:
        return ''
    support = str(plan_model.start_support if d.y_ratio <= 0.5 else plan_model.end_support)
    return next((g for g in ABUT_GROUPS if support.startswith('橋台') and support.endswith(g[:2])), '')


def refresh_abut_group(ann, plan_model=None) -> None:
    """構件判讀後更新橋台分組；使用者指定的其他分組不動，離開橋台構件時取消。橫斷面以 A1／A2 圖面區分，不在此處理。"""
    if ann.view not in (VIEW_PLAN, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
        return
    cur, new = ann.output_group.strip(), abut_group_of(ann, plan_model)
    if new and cur in ('', '橋台', *ABUT_GROUPS):
        ann.output_group = new
    elif not new and cur in ABUT_GROUPS:
        ann.output_group = ''


def shown_group(view: str, group: str) -> str:
    """輸出分組在備註視窗的顯示名稱：橋台立面圖的 A1／A2 寫成 A1橋台／A2橋台。"""
    return f'{group}橋台' if view == VIEW_SECTION and group in SECTION_ABUT_GROUPS else group


def stored_group(view: str, text: str) -> str:
    """備註視窗輸入的輸出分組 → 存檔值；只寫 A1／A2 也視為橋台。"""
    g = str(text or '').strip()
    if view == VIEW_SECTION:
        return g[:2] if g in ABUT_GROUPS else g
    return f'{g}橋台' if g in SECTION_ABUT_GROUPS else g


def plan_part_of(ann, parts) -> str:
    """下構平面圖標註屬於哪一張構件圖面：輸出分組已指定構件者優先，其次依構件編碼。"""
    if not parts:
        return ''
    g = str(ann.output_group or '').strip()
    if g in parts:
        return g
    code = str(ann.component_code or '').strip()
    if PART_TOP_SLAB in parts:
        return PART_BOTTOM_SLAB if PART_BOTTOM_SLAB in f'{code}{ann.location_text or ""}' else PART_TOP_SLAB
    if _DIAPHRAGM_CODE_RE.match(code) and PART_DIAPHRAGM in parts:
        return PART_DIAPHRAGM
    return PART_GIRDER if re.match(r'^\d+G\d+', code) else PART_SLAB


def is_section_abut_group(ann) -> bool:
    return getattr(ann, 'view', '') == VIEW_SECTION and str(getattr(ann, 'output_group', '') or '') in SECTION_ABUT_GROUPS


def _float(v) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def next_annotation_id(items: list[DefectAnnotation]) -> str:
    used = {a.id for a in items}
    n = 1
    while f'ann_{n:03d}' in used:
        n += 1
    return f'ann_{n:03d}'


def next_target_no(items: list[DefectAnnotation]) -> str:
    used = {a.target_no for a in items}
    n = 1
    while f'No.{n}' in used:
        n += 1
    return f'No.{n}'


def summarize_annotations(items: list[DefectAnnotation]) -> dict:
    """總計：count／total_area_m2／by_view 只算鋼筋外露（m²，維持舊欄位意義）；by_type 列出各種類數量。"""
    rebar = [a for a in items if normalize_repair_type(a.repair_type) == REPAIR_TYPE_REBAR]
    by_view: dict[str, dict] = {}
    for v in VALID_VIEWS:
        sub = [a for a in rebar if a.view == v]
        if sub:
            by_view[v] = {
                'count': len(sub),
                'area_m2': _round2(sum(a.area_m2 for a in sub)),
            }
    by_type: dict[str, dict] = {}
    for rtype, (unit, short) in REPAIR_TYPES.items():
        sub = [a for a in items if normalize_repair_type(a.repair_type) == rtype]
        if sub:
            # 改以 m³ 計價者不混入預設單位的合計（體積另列 volume_m3）
            qty = _round2(sum(a.quantity for a in sub if a.unit != UNIT_M3))
            vol = round_volume(sum(a.volume_raw for a in sub))
            u_lbl = unit if unit in COUNT_UNITS else '處'
            text = f'{short} {len(sub)} {u_lbl}（{format_quantity(qty, unit) if unit not in COUNT_UNITS else f"共 {len(sub)} {u_lbl}"}）'
            if vol > 0:
                text += f'（體積 {format_quantity(vol, UNIT_M3)}）'
            # 同種類依維修工法分開計算（例 一般修補與 UHPC 修補單價不同，不可合計）
            by_method: dict[str, dict] = {}
            for a in sub:
                meth = ' '.join(a.texts()[1].split())
                m = by_method.setdefault(meth, {'method': meth, 'short': method_short(meth), 'count': 0,
                                                '_qty': 0.0, '_vol': 0.0})
                m['count'] += 1
                if a.unit != UNIT_M3:
                    m['_qty'] += a.quantity
                m['_vol'] += a.volume_raw
            for m in by_method.values():
                m['quantity'] = _round2(m.pop('_qty'))
                m['volume_m3'] = round_volume(m.pop('_vol'))
            by_type[rtype] = {'count': len(sub), 'quantity': qty, 'unit': unit, 'short': short,
                              'volume_m3': vol, 'text': text, 'by_method': list(by_method.values())}
    return {
        'repair_type': REPAIR_TYPE_REBAR,
        'unit': UNIT_M2,
        'count': len(rebar),
        'total_area_m2': _round2(sum(a.area_m2 for a in rebar)),
        'total_volume_m3': round_volume(sum(a.volume_raw for a in items)),
        'by_view': by_view,
        'by_type': by_type,
        'all_count': len(items),
    }


def summary_text(items: list[DefectAnnotation]) -> str:
    """畫面與出圖用一行摘要，例：鋼筋外露 2 處（合計 1.28 m²）｜混凝土裂縫 1 處（合計長 2.40 m）｜木本植生 3 處。"""
    bt = summarize_annotations(items)['by_type']
    if not bt:
        return '缺失標註：0 處'
    parts = []
    for v in bt.values():
        methods = v.get('by_method') or []
        if len(methods) > 1:
            # 同種類有多種工法：依工法分開列出數量（不合計）
            for m in methods:
                parts.append(_summary_part(f"{v['short']}・{m['short']}", m['count'], m['quantity'], m['volume_m3'], v['unit']))
            continue
        parts.append(_summary_part(v['short'], v['count'], v['quantity'], v.get('volume_m3', 0), v['unit']))
    return '｜'.join(parts)


def _summary_part(label: str, count: int, qty: float, vol: float, unit: str) -> str:
    """一段摘要文字，例：鋼筋外露 2 處（合計 1.28 m²）。"""
    u_lbl = '座' if unit == UNIT_BRIDGE else '處'
    if unit == UNIT_M2:
        extra = f'（合計 {qty:.2f} m²）'
    elif unit == UNIT_M:
        extra = f'（合計長 {qty:.2f} m）'
    else:
        extra = ''
    if vol > 0:
        if unit in (UNIT_M2, UNIT_M) and not qty:
            extra = ''  # 全部改以 m³ 計價
        extra += f'（體積 {vol:.2f} m³）'
    return f'{label} {count} {u_lbl}{extra}'


def sync_detail_wrap_heights_cm(
    anns: list[DefectAnnotation] | None,
    default_girder_cm: int = 25,
    default_slab_cm: int = 15,
) -> tuple[int, int]:
    """若缺失標註有設定 90° 彎折（wrap_left_m / wrap_right_m），自動同步為主梁 H / 橋面板 h 修補高度（cm）。"""
    h_girder = int(default_girder_cm or 25)
    h_slab = int(default_slab_cm or 15)
    g_vals: list[int] = []
    s_vals: list[int] = []
    for a in anns or []:
        wm = max(float(getattr(a, 'wrap_left_m', 0.0) or 0.0), float(getattr(a, 'wrap_right_m', 0.0) or 0.0))
        if wm <= 0.005 or a.is_diaphragm:       # 橫隔梁另有端／中隔梁斷面圖
            continue
        cm = max(1, int(round(wm * 100)))
        tag = f'{getattr(a, "component_code", "")} {getattr(a, "location_text", "")}'
        if any(k in tag for k in ('橋面板', '懸臂', '板')) or ('S' in getattr(a, 'component_code', '') and 'G' not in getattr(a, 'component_code', '')):
            s_vals.append(cm)
        else:
            g_vals.append(cm)
    if g_vals:
        h_girder = max(g_vals)
    if s_vals:
        h_slab = max(s_vals)
    return h_girder, h_slab


def detect_plan_component(plan_model: DeckPlanModel | None, x: float, y: float, w: float, h: float, part: str = '') -> str:
    """依修補框中心點自動判讀所屬平面構件編碼（橫隔梁 → 主梁 → 橋面板）。

    part＝目前的構件圖面：只在該構件中找，框在構件外時取最近的一個。
    梁端以外（背牆、橋頭）為 A1橋台／A2橋台。
    """
    if plan_model is None:
        return ''
    cx = x + w / 2.0
    cy = y + h / 2.0
    if not part:
        for beyond, support in ((cy < float(plan_model.girder_y0_m or 0.0) - 1e-6, plan_model.start_support),
                                (cy > float(plan_model.girder_y1_m or plan_model.span_length_m) + 1e-6, plan_model.end_support)):
            g = next((g for g in ABUT_GROUPS if str(support).startswith('橋台') and str(support).endswith(g[:2])), '')
            if beyond and g:
                return g

    def gap(v: float, lo: float, hi: float) -> float:
        return max(lo - v, v - hi, 0.0)

    if part == PART_GIRDER and plan_model.girders:
        return min(plan_model.girders, key=lambda g: abs(g.center_x - cx)).code
    if part == PART_DIAPHRAGM and plan_model.diaphragms:
        return min(plan_model.diaphragms, key=lambda d: (gap(cx, d.x0, d.x1) + abs(cy - d.y_center_m))).code
    for d in (() if part == PART_SLAB else plan_model.diaphragms):
        half_t = max(0.25, d.thickness_m / 2.0 + 0.15)
        if d.x0 <= cx <= d.x1 and abs(cy - d.y_center_m) <= half_t:
            return d.code
    # 主梁左右各容許 0.10m；最外側改為不超過懸臂寬的 1/4，窄懸臂端才不會被判成主梁
    left_g = min((g.x_left for g in plan_model.girders), default=0.0)
    right_g = max((g.x_right for g in plan_model.girders), default=0.0)
    tol_l = min(0.10, max(0.0, left_g) / 4.0)
    tol_r = min(0.10, max(0.0, plan_model.full_width_m - right_g) / 4.0)
    for g in (() if part == PART_SLAB else plan_model.girders):
        if max(g.x_left - 0.10, left_g - tol_l) <= cx <= min(g.x_right + 0.10, right_g + tol_r):
            return g.code
    # 橋面板懸臂端（最外側主梁之外）：預設 S{跨}-L／S{跨}-R
    if plan_model.girders:
        s_no = max(1, int(plan_model.span_index or 1))
        if cx < left_g:
            return f'S{s_no}-L'
        if cx > right_g:
            return f'S{s_no}-R'
    for sp in plan_model.slab_panels:
        if sp.x0 <= cx <= sp.x1 and sp.y0_m <= cy <= sp.y1_m:
            return sp.code
    if part == PART_SLAB and plan_model.slab_panels:
        return min(plan_model.slab_panels, key=lambda s: gap(cx, s.x0, s.x1) + gap(cy, s.y0_m, s.y1_m)).code
    return ''


def detect_upper_component(plan_model: DeckPlanModel | None, x: float, w: float) -> str:
    """上構平面圖：框中心在護欄寬度內＝S1-L護欄／S1-R護欄，其餘＝S1橋面。"""
    if plan_model is None:
        return ''
    cx, s = x + w / 2.0, f'S{max(1, int(plan_model.span_index or 1))}'
    rail = max(0.0, float(plan_model.railing_width_m or 0.0))
    if cx <= rail:
        return f'{s}-L護欄'
    return f'{s}-R護欄' if cx >= float(plan_model.full_width_m or 0.0) - rail else f'{s}橋面'


def dimension_chains(anns: list['DefectAnnotation'], ref_width_m: float, ref_height_m: float = 0.0) -> dict:
    """缺失位置＋尺寸連續標註的配置（畫布與 DXF 共用；單位 m、左下原點，支援負座標與超出邊界標註）。

    同一列（底緣同高且尺寸線同側）的缺失串成一條水平連續尺寸，自最近參考邊起算；
    垂直方向於該列最左（尺寸線在右時為最右）一處標「距底／頂＋高度」，同列高度不同者另標高度。
    回傳 {'h': [(edge_y, above, [x...])], 'v': [(edge_x, right, [y...])]}。
    """
    rows: list[list[DefectAnnotation]] = []
    for ann in sorted(anns, key=lambda a: (a.y, a.x)):
        for row in rows:
            if abs(row[0].y - ann.y) < 0.05 and row[0].dim_h_pos == ann.dim_h_pos:
                row.append(ann)
                break
        else:
            rows.append([ann])
    h_chains: list[tuple[float, bool, list[float]]] = []
    v_chains: list[tuple[float, bool, list[float]]] = []
    rw = float(ref_width_m or 0.0)
    rh = float(ref_height_m or 0.0)
    for row in rows:
        row.sort(key=lambda a: a.x)
        above = row[0].dim_h_pos == 'above'
        edge_y = max(a.y + a.height for a in row) if above else min(a.y for a in row)
        x_pts = {round(a.x, 4) for a in row} | {round(a.x + a.width, 4) for a in row}
        all_past_right = rw > 0 and min(x_pts) >= rw - 1e-6
        right_ref = all_past_right or (row[0].view not in PLAN_VIEWS and all(a.resolved_side(rw) == 'R' for a in row))
        anchor_x = rw if (right_ref and rw > 0) else 0.0
        xs = sorted(x_pts | {round(anchor_x, 4)})
        h_chains.append((edge_y, above, xs))

        v_right = row[0].dim_v_pos == 'right'
        ref = row[-1] if v_right else row[0]
        edge_x = ref.x + ref.width if v_right else ref.x
        anchor_y = rh if (rh > 0 and ref.y >= rh - 1e-6) else 0.0
        ys = sorted({round(anchor_y, 4), round(ref.y, 4), round(ref.y + ref.height, 4)})
        v_chains.append((edge_x, v_right, ys))
        for a in row:
            if a is not ref and abs(a.height - ref.height) > 0.005:
                v_chains.append((a.x + a.width, True, sorted({round(a.y, 4), round(a.y + a.height, 4)})))
    return {'h': h_chains, 'v': v_chains}


def boundary_extension_lines(
    anns: list['DefectAnnotation'],
    ref_width_m: float,
    ref_height_m: float,
    *,
    overhang_m: float = 0.25,
) -> list[tuple[float, float, float, float]]:
    """當標註超出橋梁本體邊界 [0, W]×[0, H] 時，自動產生從橋緣延伸至標註外的參考延伸線 [(x1, y1, x2, y2)]。"""
    w = float(ref_width_m or 0.0)
    h = float(ref_height_m or 0.0)
    if w <= 0 or h <= 0 or not anns:
        return []
    ov = max(0.05, float(overhang_m))
    # 統計四側邊界需要往外延伸到的最遠端（水平沿 y=0 / y=h；垂直沿 x=0 / x=w）
    min_x_bot = 0.0
    max_x_bot = w
    min_x_top = 0.0
    max_x_top = w
    min_y_left = 0.0
    max_y_left = h
    min_y_right = 0.0
    max_y_right = h

    for a in anns:
        x0, x1 = a.x, a.x + a.width
        y0, y1 = a.y, a.y + a.height
        cy = (y0 + y1) / 2.0
        cx = (x0 + x1) / 2.0
        if x0 < -1e-4:
            if cy <= h / 2.0:
                min_x_bot = min(min_x_bot, x0 - ov)
            else:
                min_x_top = min(min_x_top, x0 - ov)
        if x1 > w + 1e-4:
            if cy <= h / 2.0:
                max_x_bot = max(max_x_bot, x1 + ov)
            else:
                max_x_top = max(max_x_top, x1 + ov)
        if y0 < -1e-4:
            if cx <= w / 2.0:
                min_y_left = min(min_y_left, y0 - ov)
            else:
                min_y_right = min(min_y_right, y0 - ov)
        if y1 > h + 1e-4:
            if cx <= w / 2.0:
                max_y_left = max(max_y_left, y1 + ov)
            else:
                max_y_right = max(max_y_right, y1 + ov)

    segs: list[tuple[float, float, float, float]] = []
    if min_x_bot < -1e-4:
        segs.append((min_x_bot, 0.0, 0.0, 0.0))
    if max_x_bot > w + 1e-4:
        segs.append((w, 0.0, max_x_bot, 0.0))
    if min_x_top < -1e-4:
        segs.append((min_x_top, h, 0.0, h))
    if max_x_top > w + 1e-4:
        segs.append((w, h, max_x_top, h))
    if min_y_left < -1e-4:
        segs.append((0.0, min_y_left, 0.0, 0.0))
    if max_y_left > h + 1e-4:
        segs.append((0.0, h, 0.0, max_y_left))
    if min_y_right < -1e-4:
        segs.append((w, min_y_right, w, 0.0))
    if max_y_right > h + 1e-4:
        segs.append((w, h, w, max_y_right))
    return segs


def plan_diaphragm_of(ann: 'DefectAnnotation', plan_model: DeckPlanModel | None):
    """平面圖標註所屬的橫隔梁（依標註中心位置判讀）；不在橫隔梁上回傳 None。"""
    if ann.view != VIEW_PLAN or plan_model is None:
        return None
    code = detect_plan_component(plan_model, ann.x, ann.y, ann.width, ann.height)
    return next((d for d in plan_model.diaphragms if d.code == code), None)


def wrap_side_labels(is_diaphragm: bool) -> tuple[str, str]:
    """90° 轉折兩側的名稱：主梁、橋面板＝左側面／右側面；橫隔梁＝正面（面向 A1）／背面（面向 A2）。"""
    return ('正面', '背面') if is_diaphragm else ('左側面', '右側面')


def end_diaphragm_wrap_shapes(anns: list['DefectAnnotation'] | None, plan_model: DeckPlanModel | None, *,
                              at_start: bool, girder_h_m: float, diaphragm_h_m: float = 0.0,
                              ) -> list[tuple['DefectAnnotation', str, float, list[tuple[float, float]]]]:
    """平面圖端隔梁缺失的 90° 轉折，在橋台立面圖上的範圍 [(標註, 正面|背面, 高, 多邊形)]。

    A1 由 A2 往 A1 看，看到端隔梁背面，且左右對調；A2 由 A1 往 A2 看，看到正面。
    多邊形座標與橋台立面圖標註相同（x 自圖面左緣、z 自主梁底起算）；懸臂隔梁沿斜底往上量。
    """
    if plan_model is None:
        return []
    ends = [d for d in plan_model.diaphragms if d.is_end and (d.y_ratio <= 0.5) == at_start]
    by_code = {d.code: d for d in ends}
    fw, g_h = float(plan_model.full_width_m), float(girder_h_m)
    out = []
    for a in anns or []:
        d = by_code.get(a.component_code.strip()) if a.is_diaphragm and a.span_index == plan_model.span_index else None
        wrap = (a.wrap_right_m if at_start else a.wrap_left_m) if d is not None else 0.0
        if wrap <= 0:
            continue
        x0, x1 = max(a.x, d.x0), min(a.x + a.width, d.x1)
        if x1 - x0 < 0.02:
            continue
        d_h = min(g_h, float(diaphragm_h_m or d.height_m or g_h))

        def depth(x: float) -> float:                 # 隔梁底距橋面板底
            if not d.is_cantilever or d.x1 - d.x0 < 1e-6:
                return d_h
            t = (x - d.x0) / (d.x1 - d.x0)
            tip = min(d_h, float(d.tip_m))
            return tip + (d_h - tip) * t if d.tip_at_left else d_h + (tip - d_h) * t

        low = [(x0, g_h - depth(x0)), (x1, g_h - depth(x1))]
        poly = low + [(x, min(g_h, z + wrap)) for x, z in reversed(low)]
        if at_start:
            poly = [(fw - x, z) for x, z in poly]
        out.append((a, '背面' if at_start else '正面', float(wrap), [(round(x, 4), round(z, 4)) for x, z in poly]))
    return out


def allowed_wrap_sides(ann: 'DefectAnnotation', plan_model: DeckPlanModel | None,
                       full_width_m: float = 0.0) -> tuple[bool, bool]:
    """判斷平面圖標註是否允許啟動左右 90° 彎折：(allow_left, allow_right)。

    1. 主梁：標註落在主梁上且寬度 ≈ 梁寬（容差 0.06m）→ 左右兩側彎折皆啟動。
    2. 橫隔梁：(正面, 背面)；標註貼齊隔梁面向 A1 的邊→正面可啟動，貼齊面向 A2 的邊→背面可啟動。
    3. 橋面板懸臂端：左緣緊貼橋梁左邊界（x <= 0.06）→ 僅左側啟動；右緣緊貼右邊界（x+w >= 全寬-0.06）→ 僅右側啟動。
    """
    if ann.view != VIEW_PLAN:
        return False, False
    fw = float((plan_model.full_width_m if plan_model is not None else 0.0) or full_width_m or 0.0)
    cx = ann.x + ann.width / 2.0
    dia = plan_diaphragm_of(ann, plan_model)
    if dia is not None:
        y0, y1 = dia.y_center_m - dia.thickness_m / 2.0, dia.y_center_m + dia.thickness_m / 2.0
        return ann.y <= y0 + 0.06, ann.y + ann.height >= y1 - 0.06
    if plan_model is not None and plan_model.girders:
        for g in plan_model.girders:
            if g.x_left - 0.08 <= cx <= g.x_right + 0.08:
                if abs(ann.width - max(0.10, g.width)) <= 0.06:
                    return True, True
    if fw > 0:
        touch_l = ann.x <= 0.06
        touch_r = (ann.x + ann.width) >= fw - 0.06
        if touch_l and not touch_r:
            return True, False
        if touch_r and not touch_l:
            return False, True
        if touch_l and touch_r:
            return True, True
    return False, False


def side_wrap_strips(anns: list['DefectAnnotation'], side: str, span_index: int, *, full_width_m: float,
                     girder_height_m: float, cantilever_m: float = 0.0,
                     span_length_m: float = 0.0, girder_code: str = '',
                     plan_model=None) -> list[tuple['DefectAnnotation', float, float, float, float]]:
    """平面圖缺失的 90° 轉折側面，在左／右側視圖上的範圍 [(ann, x, z, w, h)]（x 沿側視圖由左至右；z 自主梁底起算）。

    - 指定單根主梁（girder_code 非空，如「主梁兩側視圖」）：顯示該主梁左／右側面彎折。
    - 全橋外側（girder_code 空白，如「橋跨側視圖」）：若為梁橋（plan_model.girders >= 2），
      左側視圖僅顯示最左側主梁（G1）與左懸臂端、右側視圖僅顯示最右側主梁（Gn）與右懸臂端，
      不把中間主梁（G2、G3…）的修補位置混入全橋外側視圖。
    """
    out = []
    fw = float(full_width_m or 0.0)
    sl = float(span_length_m or 0.0)
    gc = str(girder_code or '').strip()
    girders = (getattr(plan_model, 'girders', None) or []) if plan_model is not None else []
    outer_g = (girders[0] if side == 'left' else girders[-1]) if (not gc and len(girders) >= 2) else None
    for a in anns:
        if a.view != VIEW_PLAN or a.span_index != span_index:
            continue
        if gc and a.component_code.strip() != gc and a.output_group.strip() != gc:
            continue
        wrap = a.wrap_left_m if side == 'left' else a.wrap_right_m
        if wrap <= 0 or a.is_diaphragm:         # 橫隔梁正／背面在梁間，側視圖看不到
            continue
        cx = a.x + a.width / 2.0
        on_cant = cantilever_m > 0 and (cx < cantilever_m or cx > fw - cantilever_m)
        if not gc and on_cant:
            if (side == 'left' and cx > fw / 2.0) or (side == 'right' and cx < fw / 2.0):
                continue
        if outer_g is not None and not on_cant:
            ac = a.component_code.strip()
            on_outer = (ac.lstrip('0123456789') == outer_g.code.lstrip('0123456789')) if ac else (outer_g.x_left - 0.15 <= cx <= outer_g.x_right + 0.15)
            if not on_outer:
                continue
        z0 = float(girder_height_m) if on_cant else 0.0
        sx = max(0.0, _round2(sl - (a.y + a.height))) if (side == 'right' and sl > 0) else a.y
        out.append((a, sx, z0, a.height, wrap))
    return out


def wrap_strip_tag(ann: 'DefectAnnotation', side: str) -> str:
    """平面圖 90° 轉折側面在側視圖上的標示：No.2 3G1-4L~6L（橋面板端緣為 No.2 S1-L）。"""
    code = ann.component_code.strip()
    loc = code
    if _GIRDER_CODE_RE.match(code):
        loc = girder_side_location(code, ann.y, ann.y + ann.height, 'L' if side == 'left' else 'R')
    return f'{ann.target_no.strip() or ann.id} {loc}'.strip()


def side_note_on_plan(ann: 'DefectAnnotation') -> bool:
    """側視圖的主梁側面／橋面板端緣標註：側視圖只標編號與位置，引線說明寫在下構平面圖。護欄等平面圖看不到者仍留在側視圖。"""
    code = ann.component_code.strip()
    return ann.view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT) and bool(_GIRDER_CODE_RE.match(code) or _DECK_EDGE_CODE_RE.match(code))


def shares_callout(a: 'DefectAnnotation', b: 'DefectAnnotation') -> bool:
    """兩筆標註是否寫在同一則引線說明：側面缺失（不分左、右側視圖）與平面圖同編號者併成一則。"""
    def home(x):
        return VIEW_PLAN if side_note_on_plan(x) else (x.view, is_rail_inner(x))
    return a.span_index == b.span_index and home(a) == home(b) and callout_group_key(a) == callout_group_key(b)


def synced_output_group(ann: 'DefectAnnotation', new: 'DefectAnnotation', plan_model=None) -> str:
    """備註同步時 ann 的輸出分組：平面圖與側視圖各自分組；單根主梁、橋台的分組不套到其他構件。"""
    if abut_group_of(ann, plan_model) != abut_group_of(new, plan_model) or RAIL_INNER in (ann.output_group, new.output_group):
        return ann.output_group
    if (ann.view == VIEW_PLAN) != (new.view == VIEW_PLAN):
        return ann.output_group
    if is_girder_group(new.output_group) and ann.component_code.strip() != new.output_group.strip():
        return ann.output_group
    return new.output_group


def holds_group_location(ann: 'DefectAnnotation', span_length_m: float) -> bool:
    """側面標註的維修位置被填成整組位置（v6.90 以前的備註視窗只能填在單筆）：列出多處且含自己的里程。"""
    own = squash(ann.location_code(span_length_m)).split('-', 1)[-1]
    txt = squash(ann.location_text)
    return bool(own) and '、' in txt and own in txt and side_note_on_plan(ann)


def _side_location(ann: 'DefectAnnotation', span_length_m: float) -> str:
    """側面標註的維修位置：自訂文字優先（只寫 20L 時補上主梁編號）。"""
    code = ann.component_code.strip()
    txt = '' if holds_group_location(ann, span_length_m) else ann.location_text.strip().replace('\n', ' ')
    if txt and re.fullmatch(r'[\d.]+[LR](~[\d.]+[LR])?', txt):
        return f'{code}-{txt}'
    return txt or ann.location_code(span_length_m) or code


def side_ann_tag(ann: 'DefectAnnotation', span_length_m: float) -> str:
    return f'{ann.target_no.strip() or ann.id} {_side_location(ann, span_length_m)}'.strip()


def _same_place(plan_ann: 'DefectAnnotation', side_ann: 'DefectAnnotation', mid: float) -> bool:
    """側視圖標註與同編號平面圖標註是否為同一處（里程範圍相同，且該側已設彎折或為同一個框）：數量已計於平面圖，不重複列。"""
    if plan_ann.component_code.strip() != side_ann.component_code.strip():
        return False
    if abs(plan_ann.height - side_ann.width) > 0.05 or abs(plan_ann.y + plan_ann.height / 2.0 - mid) > 0.05:
        return False
    wrap = plan_ann.wrap_left_m if side_ann.view == VIEW_SIDE_LEFT else plan_ann.wrap_right_m
    return wrap > 0 or abs(plan_ann.width - side_ann.height) <= 0.05


def side_notes_for_plan(anns: list['DefectAnnotation'], span_index: int, plan_model) -> list['DefectAnnotation']:
    """側視圖的側面標註投影成平面圖標註（只供引線說明；位於主梁左／右緣），與同編號的平面圖標註併成一則。"""
    out = []
    span_l = max(3.0, float(getattr(plan_model, 'span_length_m', 0.0) or 15.0))
    girders = {g.code.lstrip('0123456789'): g for g in (getattr(plan_model, 'girders', None) or [])}
    for a in anns or []:
        if a.span_index != span_index or not side_note_on_plan(a):
            continue
        left = a.view == VIEW_SIDE_LEFT
        g = girders.get(a.component_code.strip().lstrip('0123456789'))
        if g is not None:
            edge = g.x_left if left else g.x_right
        else:
            edge = 0.0 if left else float(getattr(plan_model, 'full_width_m', 0.0) or 0.0)
        mid = a.x + a.width / 2.0
        mid = mid if left else span_l - mid
        peers = [p for p in anns if p.view == VIEW_PLAN and p.span_index == span_index and callout_group_key(p) == callout_group_key(a)]
        if any(_same_place(p, a, mid) for p in peers):
            continue
        peer = peers[0] if peers else None
        # 寬高保留原尺寸供數量算式，只把中心放在主梁側緣
        out.append(replace(
            a, view=VIEW_PLAN, x=edge - a.width / 2.0, y=mid - a.height / 2.0, loc_override=_side_location(a, span_l),
            location_text='', output_group=peer.output_group if peer is not None else '',
            shape_box=[], shape_poly=[], area_override_m2=0.0, area_formula='', from_side=True,
        ))
    return out


def side_group_match(ann: 'DefectAnnotation', group: str) -> bool:
    """側視圖標註是否屬於指定主梁圖面：輸出分組相同，或歸在該主梁（side_out_group）。"""
    return ann.output_group == group or side_out_group(ann) == group


def rail_inner_code(span_index: int, view: str) -> str:
    """護欄內側的構件編號 S1-LI、S1-RI；看左護欄內側時人面向左側，圖面方向與右側視圖相同。"""
    return f'S{max(1, int(span_index or 1))}-{"L" if view == VIEW_SIDE_RIGHT else "R"}I'


def is_rail_inner(ann) -> bool:
    """畫在護欄內側視圖的標註。"""
    return ann.view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT) and ann.output_group == RAIL_INNER


def is_girder_group(group: str) -> bool:
    """輸出分組是單根主梁（1G2、3G4…），對應該主梁自己的側視圖。"""
    return bool(_GIRDER_CODE_RE.match(str(group or '').strip()))


def side_out_group(ann: 'DefectAnnotation') -> str:
    """側視圖標註的出圖分組：主梁側面一律歸到該主梁（未分組或只寫「主梁」者不混成一張），其餘依輸出分組。"""
    code, g = ann.component_code.strip(), ann.output_group.strip()
    return code if is_girder_group(code) and g in ('', PART_GIRDER) else g


# ── 引線合併與 CAD 鏡像 ──────────────────────────────────────────────────

def callout_group_key(ann: DefectAnnotation) -> str:
    """引線說明分組鍵：明確指定 leader_group 者共用同一引線，否則沿用同一編號 (target_no) 合併。"""
    if ann.leader_group.strip():
        return f'grp:{ann.leader_group.strip()}'
    return ann.target_no.strip() or ann.id


def _callout_sheet(ann: DefectAnnotation) -> tuple[str, int]:
    """引線說明所在的圖面 (視圖, 跨／墩)；側視圖的側面標註算在下構平面圖。"""
    return (VIEW_PLAN if side_note_on_plan(ann) else f'{ann.view}:{RAIL_INNER}' if is_rail_inner(ann) else ann.view), ann.span_index


def number_peers(items: list[DefectAnnotation], ann: DefectAnnotation) -> list[DefectAnnotation]:
    """同一則引線中與 ann 同編號的標註（含側視圖的側面標註與 ann 自己）；沒有編號時只有自己。"""
    if not ann.target_no.strip():
        return [ann]
    key, sheet = callout_group_key(ann), _callout_sheet(ann)
    return [a for a in items if a.id == ann.id or (
        a.target_no.strip() == ann.target_no.strip() and callout_group_key(a) == key and _callout_sheet(a) == sheet)]


def number_targets(items: list[DefectAnnotation], ids) -> list[DefectAnnotation]:
    """多選改編號時實際要改的標註：選到同編號群組在該圖的全部標註時，連同側視圖的側面標註一起改。"""
    picked = [a for a in items if a.id in set(ids)]
    out = {a.id for a in picked}
    for a in picked:
        peers = number_peers(items, a)
        if all(p.id in ids for p in peers if p.view == a.view):
            out |= {p.id for p in peers}
    return [a for a in items if a.id in out]


def number_conflicts(items: list[DefectAnnotation], targets: list[DefectAnnotation], new_no: str) -> list[DefectAnnotation]:
    """同一圖面上已經使用 new_no 的其他標註。"""
    ids, sheets = {a.id for a in targets}, {_callout_sheet(a) for a in targets}
    return [a for a in items if a.id not in ids and a.target_no.strip() == new_no and _callout_sheet(a) in sheets]


def same_defect_signature(ann: DefectAnnotation) -> tuple[str, str, str, str]:
    """判定「相同劣化」的特徵簽章：(修補種類, 劣化類型, 維修工法, 輸出分組)。"""
    det, meth = ann.texts()
    return (normalize_repair_type(ann.repair_type), det, meth, ann.output_group.strip())


def next_leader_group_id(items: list[DefectAnnotation]) -> str:
    used = {a.leader_group for a in items if a.leader_group}
    n = 1
    while f'G{n}' in used:
        n += 1
    return f'G{n}'


def merge_annotations_leader(
    items: list[DefectAnnotation],
    target_ids: list[str] | set[str],
    *,
    unify_no: bool = False,
) -> int:
    """將指定標註合併共用一條引線（回傳合併筆數）。

    - unify_no=True ：全部改為首筆標註的 target_no，並同步劣化類型／維修工法（與既有同編號合併完全一致）。
    - unify_no=False：保留各自編號（引線標題顯示 No.1、No.2），透過 leader_group 共用一條引線。
    """
    id_set = set(target_ids)
    picked = [a for a in items if a.id in id_set]
    if len(picked) < 2:
        return 0
    lead = picked[0]
    lead_loc = next((a.custom_location for a in picked if a.custom_location), '')
    lead_det = next((a.deterioration.strip() for a in picked if a.deterioration.strip()), '')
    lead_meth = next((a.method.strip() for a in picked if a.method.strip()), '')
    lead_note = next((a.note.strip() for a in picked if a.note.strip()), '')
    merged_photos = list(dict.fromkeys(p for a in picked for p in (a.photo_refs or ()) if p))
    if unify_no:
        no = lead.target_no.strip() or next_target_no(items)
        for a in picked:
            a.target_no = no
            a.leader_group = ''
            if lead_loc and not a.location_text.strip():
                a.location_text = lead_loc
            if lead_det and not a.deterioration.strip():
                a.deterioration = lead_det
            if lead_meth and not a.method.strip():
                a.method = lead_meth
            if lead_note and not a.note.strip():
                a.note = lead_note
            if merged_photos:
                a.photo_refs = list(merged_photos)
    else:
        grp = next((a.leader_group.strip() for a in picked if a.leader_group.strip()), '') or next_leader_group_id(items)
        for a in picked:
            a.leader_group = grp
            if lead_loc and not a.location_text.strip():
                a.location_text = lead_loc
            if lead_det and not a.deterioration.strip():
                a.deterioration = lead_det
            if lead_meth and not a.method.strip():
                a.method = lead_meth
            if lead_note and not a.note.strip():
                a.note = lead_note
            # 各自保留編號時，照片關聯也各自保留（否則所有照片都會標成群組內第一個 No.x）
    return len(picked)


def auto_merge_same_defects(
    items: list[DefectAnnotation],
    *,
    view: str,
    span_index: int = 1,
    unify_no: bool = False,
) -> tuple[int, int]:
    """自動將目前圖面（同 view＋span_index）內「相同劣化」的標註合併引線。

    回傳 (合併的群組數, 受影響的標註筆數)。
    """
    is_span_view = view != VIEW_SECTION          # 橋墩圖的 span_index 為墩號
    cand = [a for a in items if a.view == view and (not is_span_view or a.span_index == span_index)]
    buckets: dict[tuple[str, str, str, str], list[DefectAnnotation]] = {}
    for a in cand:
        buckets.setdefault(same_defect_signature(a), []).append(a)
    merged_groups = 0
    affected = 0
    for grp in buckets.values():
        if len(grp) < 2:
            continue
        keys = {callout_group_key(a) for a in grp}
        if len(keys) <= 1 and (not unify_no or len({a.target_no for a in grp}) <= 1):
            continue
        cnt = merge_annotations_leader(items, [a.id for a in grp], unify_no=unify_no)
        if cnt >= 2:
            merged_groups += 1
            affected += cnt
    return merged_groups, affected


def unmerge_annotations_leader(items: list[DefectAnnotation], target_ids: list[str] | set[str]) -> int:
    """解除指定標註的引線合併（拆回各自獨立引線；若與同圖其他標註撞編號，自動配發新編號）。"""
    id_set = set(target_ids)
    changed = 0
    for a in items:
        if a.id not in id_set:
            continue
        siblings = [b for b in items if b.id != a.id and b.view == a.view and b.span_index == a.span_index]
        same_key = any(callout_group_key(b) == callout_group_key(a) for b in siblings)
        if not a.leader_group and not same_key:
            continue
        a.leader_group = ''
        if any(b.target_no == a.target_no and a.target_no for b in siblings):
            a.target_no = next_target_no(items)
        changed += 1
    return changed


def _flip_location_text(text: str, axis: str) -> str:
    """鏡像時智慧對調維修位置中的左右／上下游或起終點字樣（如 S1-L ↔ S1-R、上游 ↔ 下游、A1 ↔ A2）。"""
    s = str(text or '')
    if not s:
        return s
    if axis == 'vertical':
        # 左右鏡像：先用暫存標記避免雙重替換
        pairs = (
            (r'(?<![A-Za-z])L(?![A-Za-z])', r'(?<![A-Za-z])R(?![A-Za-z])', 'L', 'R'),
            ('左', '右', '左', '右'),
            ('上游', '下游', '上游', '下游'),
        )
        for pat_a, pat_b, rep_a, rep_b in pairs:
            tok_a, tok_b = '\x01A\x01', '\x01B\x01'
            s = re.sub(pat_a, tok_a, s)
            s = re.sub(pat_b, tok_b, s)
            s = s.replace(tok_a, rep_b).replace(tok_b, rep_a)
        return s
    # 上下鏡像（起終點／橋台 A1↔A2；中文與數字相鄰無 \b，改用英數邊界）
    for pat_a, pat_b, rep_a, rep_b in (
        (r'(?<![A-Za-z0-9])A1(?![A-Za-z0-9])', r'(?<![A-Za-z0-9])A2(?![A-Za-z0-9])', 'A1', 'A2'),
        ('起點', '終點', '起點', '終點'),
    ):
        tok_a, tok_b = '\x01A\x01', '\x01B\x01'
        s = re.sub(pat_a, tok_a, s)
        s = re.sub(pat_b, tok_b, s)
        s = s.replace(tok_a, rep_b).replace(tok_b, rep_a)
    return s


def mirror_annotation(
    ann: DefectAnnotation,
    *,
    axis: str,
    axis_pos: float,
    ref_width_m: float,
    ref_height_m: float,
    new_id: str,
    new_target_no: str | None = None,
    plan_model: DeckPlanModel | None = None,
) -> DefectAnnotation:
    """類似 CAD MIRROR 指令：依垂直軸（左右鏡像）或水平軸（上下鏡像）產生鏡像後的標註。

    - axis='vertical'  ：對 X = axis_pos 左右鏡像；自動對調 wrap_left_m↔wrap_right_m、dim_v_pos、立面 side、位置 L↔R/左↔右/上游↔下游。
    - axis='horizontal'：對 Y = axis_pos 上下鏡像；自動對調 dim_h_pos、位置 A1↔A2/起點↔終點。
    - 支援橋梁本體外側（負座標或超出全寬／跨長）對稱鏡像；預設沿用原 target_no 與 leader_group。
    """
    margin_x = max(5.0, float(ref_width_m) * 0.5)
    margin_y = max(5.0, float(ref_height_m) * 0.5)
    nx, ny = ann.x, ann.y
    wl, wr = ann.wrap_left_m, ann.wrap_right_m
    dh, dv = ann.dim_h_pos, ann.dim_v_pos
    side = ann.side
    if axis == 'vertical':
        raw_x = 2.0 * float(axis_pos) - (ann.x + ann.width)
        nx = _round2(max(-margin_x, min(float(ref_width_m) + margin_x - ann.width, raw_x)))
        if not ann.is_diaphragm:                # 橫隔梁正／背面沿橋長方向，左右鏡像不對調
            wl, wr = wr, wl
        dv = 'right' if dv == 'left' else 'left'
        if ann.view in ELEVATION_VIEWS:
            side = 'R' if ann.resolved_side(ref_width_m) == 'L' else 'L'
    else:
        raw_y = 2.0 * float(axis_pos) - (ann.y + ann.height)
        ny = _round2(max(-margin_y, min(float(ref_height_m) + margin_y - ann.height, raw_y)))
        dh = 'above' if dh == 'below' else 'below'
        if ann.is_diaphragm:
            wl, wr = wr, wl

    comp = ann.component_code
    if ann.view == VIEW_PLAN and plan_model is not None:
        detected = detect_plan_component(plan_model, nx, ny, ann.width, ann.height)
        if detected:
            comp = detected

    out = replace(
        ann,
        id=new_id,
        x=nx,
        y=ny,
        side=side,
        target_no=ann.target_no if new_target_no is None else new_target_no,
        component_code=comp,
        location_text=_flip_location_text(ann.custom_location_raw, axis),
        location_auto='',
        wrap_left_m=wl,
        wrap_right_m=wr,
        dim_h_pos=dh,
        dim_v_pos=dv,
        callout_loc={},
        leader_line={},
        leader_ok=[],           # 位置已改變，說明文字需重新確認
    )
    refresh_abut_group(out, plan_model)
    return out


def flip_annotation_x(ann: DefectAnnotation, ref_width_m: float) -> None:
    """圖面改為左右對調時，將標註（含點選構件的外形）移到同一構件的新位置；編號、面積、文字與引線不變。"""
    fw = float(ref_width_m)
    valid = ann.shape_valid
    ann.side = 'R' if ann.resolved_side(fw) == 'L' else 'L'
    ann.x = _round2(fw - ann.x - ann.width)
    ann.dim_v_pos = 'right' if ann.dim_v_pos == 'left' else 'left'
    if 'u' in ann.leader_line:
        ann.leader_line = {**ann.leader_line, 'u': round(1.0 - ann.leader_line['u'], 3)}
    ann.shape_poly = [[round(fw - px, 3), py] for px, py in ann.shape_poly]
    if valid:
        ann.shape_box = ann.current_shape_signature()


# ── 延伸線段與水流方向（上下游側） ─────────────────────────────────────────

FLOW_NONE = ''
FLOW_L2R = 'L2R'   # 左 → 右（左＝上游側、右＝下游側）
FLOW_R2L = 'R2L'   # 右 → 左（右＝上游側、左＝下游側）
FLOW_T2B = 'T2B'   # 上 → 下（上＝上游側、下＝下游側）
FLOW_B2T = 'B2T'   # 下 → 上（下＝上游側、上＝下游側）

FLOW_CHOICES: tuple[tuple[str, str], ...] = (
    (FLOW_NONE, '水流：未標示'),
    (FLOW_L2R, '水流：左 → 右（左上游／右下游）'),
    (FLOW_R2L, '水流：右 → 左（右上游／左下游）'),
    (FLOW_T2B, '水流：上 → 下（上上游／下下游）'),
    (FLOW_B2T, '水流：下 → 上（下上游／上下游）'),
)
_VALID_FLOWS = {k for k, _ in FLOW_CHOICES}


def mirror_flow_direction(fd: str) -> str:
    """由背面看時左右相反：左→右 ↔ 右→左，其餘不變。"""
    return {FLOW_L2R: FLOW_R2L, FLOW_R2L: FLOW_L2R}.get(fd, fd)


def rotate_flow_direction(fd: str, deg: int) -> str:
    """平面圖轉 90°／270° 後看到的水流方向（存檔一律以直式為準）。"""
    order = (FLOW_L2R, FLOW_B2T, FLOW_R2L, FLOW_T2B)            # 逆時針每 90°
    return order[(order.index(fd) + int(deg or 0) // 90) % 4] if fd in order else fd


def on_pier(item, pier_no: int, pier_count: int) -> bool:
    """橋墩圖標註／延伸線是否屬於第 pier_no 墩；墩號超出現有墩數者（舊版沿用跨號 S3…）歸到最後一墩。"""
    n = max(1, int(getattr(item, 'span_index', 1) or 1))
    return (min(n, pier_count) if pier_count > 0 else n) == pier_no


def normalize_flow_direction(raw) -> str:
    s = str(raw or '').strip().upper()
    return s if s in _VALID_FLOWS else FLOW_NONE


def plan_flow_key(upper: bool, part: str = '', span: int = 0) -> str:
    """平面圖水流設定的圖面鍵：上構／下構／下構構件 × 跨別（0＝全橋），每張圖各自獨立。"""
    return f'{"upper" if upper else ("lower:" + part if part else "lower")}@{int(span or 0)}'


# 平面圖水流圖示的位置＝箭頭中心在橋面上的比例（左→右、上→下，以看到的方向計）；存檔的 offset 為與下列基準點的差
_FLOW_ANCHORS = {(True, False): (0.5, -0.075), (False, False): (-0.2, 0.42),      # (箭頭是否水平, 橫式)
                 (True, True): (0.75, 1.0), (False, True): (0.5, 0.5)}


def plan_flow_point(offset, arrow_horizontal: bool, horiz: bool) -> tuple[float, float] | None:
    """拖曳過的水流圖示在橋面上的比例位置（製圖區與出圖共用）；沒拖曳過＝None，放在橋面外側的預設位置。"""
    dx, dy = (float(v or 0.0) for v in (offset or (0.0, 0.0)))
    if abs(dx) < 1e-4 and abs(dy) < 1e-4:
        return None
    u, v = _FLOW_ANCHORS[bool(arrow_horizontal), bool(horiz)]
    return u + dx, v + dy


def plan_flow_offset(u: float, v: float, arrow_horizontal: bool, horiz: bool) -> tuple[float, float]:
    """plan_flow_point 的反算；剛好落在基準點時略為偏移，仍視為已拖曳。"""
    au, av = _FLOW_ANCHORS[bool(arrow_horizontal), bool(horiz)]
    dx, dy = round(u - au, 4), round(v - av, 4)
    return (dx, dy) if abs(dx) >= 1e-3 or abs(dy) >= 1e-3 else (0.001, 0.0)


def normalize_plan_flows(raw) -> dict[str, dict]:
    """各平面圖水流設定 {圖面鍵: {'dir': 方向, 'offset': [dx, dy]}}；空白方向＝該圖不標示。"""
    out = {}
    for key, v in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(v, dict) or '@' not in str(key):
            continue
        try:
            dx, dy = (float(x) for x in (v.get('offset') or (0.0, 0.0)))
        except (TypeError, ValueError):
            dx = dy = 0.0
        out[str(key)] = {'dir': normalize_flow_direction(v.get('dir')), 'offset': [round(dx, 4), round(dy, 4)]}
        try:
            hx, hy = (float(x) for x in v['offset_h'])
            out[str(key)]['offset_h'] = [round(hx, 4), round(hy, 4)]
        except (KeyError, TypeError, ValueError):
            pass
    return out


def plan_flow_of(flows, key: str, default_dir: str = FLOW_NONE,
                 default_offset=(0.0, 0.0), *, horiz: bool = False) -> tuple[str, tuple[float, float]]:
    """這張平面圖在直式或橫式的 (水流方向, 圖示偏移)；沒有個別設定時沿用舊檔上構／下構共用的設定。

    v8.10 以前直式、橫式共用一組偏移（offset）；橫式另外拖曳過才有 offset_h。
    """
    v = (flows or {}).get(key)
    if v is None:
        return normalize_flow_direction(default_dir), tuple(default_offset or (0.0, 0.0))
    return v['dir'], tuple(v.get('offset_h') or v['offset']) if horiz else tuple(v['offset'])


def side_flow_tag(flow_direction: str, side: str) -> str:
    """依水流方向回傳左／右側視圖對應的「上游側」或「下游側」（無或縱向水流回傳空字串）。"""
    fd = normalize_flow_direction(flow_direction)
    if fd == FLOW_L2R:
        return '上游側' if side == 'left' else '下游側'
    if fd == FLOW_R2L:
        return '下游側' if side == 'left' else '上游側'
    return ''


@dataclass
class ExtensionLine:
    """圖面手動延伸線段（如橋台翼牆、外側參考基準線；左下角原點、單位 m，支援負座標與超出邊界）。"""

    id: str
    view: str = VIEW_PLAN
    span_index: int = 1
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    label: str = ''
    dashed: bool = True
    group: str = ''               # RAIL_INNER＝畫在護欄內側視圖

    @property
    def length_m(self) -> float:
        return _round2(((self.x2 - self.x1) ** 2 + (self.y2 - self.y1) ** 2) ** 0.5)

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'view': self.view,
            'span_index': int(self.span_index),
            'x1': _round2(self.x1),
            'y1': _round2(self.y1),
            'x2': _round2(self.x2),
            'y2': _round2(self.y2),
            'label': self.label,
            'dashed': bool(self.dashed),
            **({'group': self.group} if self.group else {}),
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'ExtensionLine':
        view = str(raw.get('view') or VIEW_PLAN)
        if view not in VALID_VIEWS:
            view = VIEW_PLAN
        return cls(
            id=str(raw.get('id') or 'ext_001'),
            view=view,
            span_index=max(1, int(raw.get('span_index') or 1)),
            x1=_round2(_float(raw.get('x1'))),
            y1=_round2(_float(raw.get('y1'))),
            x2=_round2(_float(raw.get('x2'))),
            y2=_round2(_float(raw.get('y2'))),
            label=str(raw.get('label') or '').strip(),
            dashed=bool(raw.get('dashed', True)),
            group=RAIL_INNER if raw.get('group') == RAIL_INNER else '',
        )


def next_extension_line_id(lines: list[ExtensionLine]) -> str:
    used = {ln.id for ln in lines}
    n = 1
    while f'ext_{n:03d}' in used:
        n += 1
    return f'ext_{n:03d}'


def classify_repair_type(component: str, text: str) -> str:
    """依構件與劣化文字判斷修補種類（鋼筋外露 → 金屬護欄 → 裂縫 → 植生 → 其他）。"""
    comp = str(component or '')
    blob = f'{comp} {text or ""}'
    if any(k in blob for k in _REBAR_KEYWORDS):
        return REPAIR_TYPE_REBAR
    if any(k in comp for k in _RAIL_COMPONENTS) and any(k in blob for k in _RAIL_KEYWORDS) \
            and '混凝土' not in str(text or ''):
        return REPAIR_TYPE_RAIL
    if any(k in blob for k in _CRACK_KEYWORDS):
        return REPAIR_TYPE_CRACK
    if any(k in blob for k in _VEG_KEYWORDS):
        return REPAIR_TYPE_VEG
    if any(k in blob for k in _CLEAN_KEYWORDS):
        return REPAIR_TYPE_CLEAN
    return REPAIR_TYPE_OTHER


def _u_value(raw) -> int:
    found = re.search(r'\d', str(raw or ''))
    return int(found[0]) if found else 0


def _scan_defects(scan: dict) -> list[dict]:
    """掃描結果 → 缺失列（構件、位置代碼、劣化、備註、工法、數量、U、der_id）；相容 BMS 掃描檔與簡化格式。"""
    out: list[dict] = []
    rows = scan.get('rows') or []
    if any(isinstance(r, dict) and 'keys' in r for r in rows):
        from bridgefill.core.matching import defects_from_scan
        for d in defects_from_scan(scan, '本期'):
            f = d.fields or {}
            out.append({
                'component': d.display, 'code': d.code, 'deterioration': d.deterioration,
                'remark': str(f.get('remark') or ''), 'method': str(f.get('method') or ''),
                'amount': str(f.get('amount') or ''), 'unit': str(f.get('unit') or ''),
                'u': _u_value(f.get('u') or (d.deru[3:4] if len(d.deru or '') >= 4 else '')),
                'der_id': d.der_id, 'repaired': bool(d.repaired),
            })
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        comp = str(row.get('component') or '').strip()
        code = str(row.get('location') or row.get('position') or row.get('label') or '').strip()
        for d in row.get('defects') or []:
            if not isinstance(d, dict) or (d.get('status') and d.get('status') != '缺失'):
                continue
            f = d.get('fields') or {}
            deru = str(d.get('deru') or '')
            u_raw = f.get('u') or (deru[3:4] if len(deru) >= 4 else '')
            out.append({
                'component': comp, 'code': code,
                'deterioration': str(d.get('deterioration') or f.get('deterioration') or '').strip(),
                'remark': str(f.get('remark') or '').strip(), 'method': str(f.get('method') or '').strip(),
                'amount': str(f.get('amount') or ''), 'unit': str(f.get('unit') or ''),
                'u': _u_value(u_raw) if str(u_raw).strip() else -1,
                'der_id': str(d.get('der_id') or ''), 'repaired': bool(d.get('repaired')),
            })
    return out


def extract_rebar_targets(latest_scan: dict | None, *, min_u: int = 0) -> list[dict]:
    """從最新期掃描結果列出全部缺失，供一鍵帶入圖面標註（target['repair_type'] 依劣化自動判斷）。

    min_u＝2 時剔除 U＝1（及已維修）的缺失；未記錄 U 的項目不剔除。
    """
    if not isinstance(latest_scan, dict):
        return []
    out: list[dict] = []
    idx = 0
    for d in _scan_defects(latest_scan):
        if d['repaired'] or (min_u and 0 <= d['u'] < min_u):
            continue
        comp, code, det, remark = d['component'], d['code'], d['deterioration'], d['remark']
        rtype = classify_repair_type(comp, f'{det} {remark} {d["method"]}')
        idx += 1
        parsed = parse_size_from_text(remark) or parse_size_from_text(d['amount'])
        depth = parse_depth_from_text(remark) or parse_depth_from_text(d['amount'])
        if parsed:
            w, h = parsed
        elif rtype in LENGTH_TYPES:
            w, h = (1.0, 0.15)
        elif rtype == REPAIR_TYPE_VEG:
            w, h = 0.6, 0.6
        elif rtype == REPAIR_TYPE_CLEAN:
            w, h = 1.6, 1.0
        else:
            w, h = 1.0, 0.6
        if rtype in LENGTH_TYPES and not parsed and d['unit'] in ('m', '公尺', 'M'):
            try:
                w = max(0.1, float(d['amount']))
            except ValueError:
                pass
        # 依構件名稱推測預設圖面
        if '橋墩' in comp or '墩' in comp or '帽梁' in comp:
            suggested_view = VIEW_PIER
        elif '護欄' in comp or '欄杆' in comp:
            suggested_view = VIEW_PLAN_UPPER
        elif '主梁' in comp or '大梁' in comp:
            suggested_view = VIEW_SECTION
        else:
            suggested_view = VIEW_PLAN
        u_txt = f'U{d["u"]} ' if d['u'] >= 0 else ''
        out.append({
            'target_no': f'No.{idx}',
            'der_id': d['der_id'],
            'component': comp,
            'code': code,
            'deterioration': det,
            'method': d['method'],
            'remark': remark,
            'u': d['u'],
            'width': w,
            'height': h,
            'depth': depth,
            'suggested_view': suggested_view,
            'repair_type': rtype,
            'label': f'{u_txt}' + ('' if rtype == REPAIR_TYPE_REBAR else f'[{short_name(rtype)}] ')
                     + f'{code}{comp} {det}'.strip() + (f'（{w:.2f}×{h:.2f}m）' if parsed else ''),
        })
    return out


_PHOTO_NO_RE = re.compile(r'^\s*(No\.?\s*\d+)[\s_\-]*', re.IGNORECASE)
_DET_WORDS = ('混凝土剝落', '鋼筋外露', '保護層', '混凝土裂縫', '裂縫', '木本植生', '植生', '護欄高度', '金屬護欄', '支承',
              '鋼筋', '剝落', '蜂窩', '白華', '沖刷', '淘空', '損傷', '破損', '變形', '鏽', '銹', '堵塞', '滲水', '漏水')


def parse_photo_caption(caption: str) -> dict:
    """劣化照片標題（例「No.3 1G1-主梁混凝土剝落鋼筋外露」「S1橋面板_混凝土剝落鋼筋外露」）
    → {'target_no', 'location', 'deterioration'}，供備註視窗帶入劣化位置。"""
    s = str(caption or '').replace('%%U', '').strip()
    s = re.sub(r'\.(jpe?g|png|bmp|tif+)$', '', s, flags=re.IGNORECASE)
    no = ''
    m = _PHOTO_NO_RE.match(s)
    if m:
        no = 'No.' + re.sub(r'\D', '', m.group(1))
        s = s[m.end():]
    s = s.strip()
    cut = min((s.find(w) for w in _DET_WORDS if s.find(w) > 0), default=-1)
    if cut > 0:
        loc, det = s[:cut], s[cut:]
    else:
        parts = re.split(r'[_\s]+', s, maxsplit=1)
        loc, det = (parts[0], parts[1]) if len(parts) == 2 else ('', s)
    return {'target_no': no, 'location': loc.strip(' -_、'), 'deterioration': det.strip(' -_')}


def load_annotations(folder: Path | str | None) -> list[DefectAnnotation]:
    if not folder:
        return []
    path = Path(folder) / BASIC / ANNOTATIONS_FILE
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    items = raw.get('items') if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    return [DefectAnnotation.from_dict(x) for x in items if isinstance(x, dict)]


def load_annotations_extras(folder: Path | str | None) -> dict:
    """讀取 annotations.json 中的輔助設定：水流方向（含上構/下構獨立）、水流偏移、延伸線段與各橋獨立製圖區狀態。"""
    empty = {
        'flow_direction': FLOW_NONE,
        'flow_direction_upper': FLOW_NONE,
        'flow_direction_lower': FLOW_NONE,
        'flow_offset_rel': (0.0, 0.0),
        'extension_lines': [],
        'diagram_state': {},
    }
    if not folder:
        return empty
    path = Path(folder) / BASIC / ANNOTATIONS_FILE
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    fd = normalize_flow_direction(raw.get('flow_direction'))
    # 舊檔無獨立上/下構水流欄位時，兩者皆沿用舊版 flow_direction
    fd_up = normalize_flow_direction(raw['flow_direction_upper']) if 'flow_direction_upper' in raw else fd
    fd_lo = normalize_flow_direction(raw['flow_direction_lower']) if 'flow_direction_lower' in raw else fd
    raw_off = raw.get('flow_offset_rel')
    if isinstance(raw_off, (list, tuple)) and len(raw_off) >= 2:
        try:
            foff = (float(raw_off[0]), float(raw_off[1]))
        except (TypeError, ValueError):
            foff = (0.0, 0.0)
    else:
        foff = (0.0, 0.0)
    raw_lines = raw.get('extension_lines') or []
    lines = [ExtensionLine.from_dict(x) for x in raw_lines if isinstance(x, dict)]
    dstate = dict(raw.get('diagram_state')) if isinstance(raw.get('diagram_state'), dict) else {}
    return {
        'flow_direction': fd,
        'flow_direction_upper': fd_up,
        'flow_direction_lower': fd_lo,
        'flow_offset_rel': foff,
        'extension_lines': lines,
        'diagram_state': dstate,
    }


def save_annotations(
    folder: Path | str,
    items: list[DefectAnnotation],
    *,
    ref_width_m: float = 0.0,
    flow_direction: str = FLOW_NONE,
    flow_direction_upper: str | None = None,
    flow_direction_lower: str | None = None,
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    extension_lines: list[ExtensionLine] | None = None,
    diagram_state: dict | None = None,
) -> Path:
    path = Path(folder) / BASIC / ANNOTATIONS_FILE
    dx_r = round(float(flow_offset_rel[0]), 4) if flow_offset_rel else 0.0
    dy_r = round(float(flow_offset_rel[1]), 4) if flow_offset_rel else 0.0
    fd = normalize_flow_direction(flow_direction)
    fd_up = normalize_flow_direction(flow_direction_upper) if flow_direction_upper is not None else fd
    fd_lo = normalize_flow_direction(flow_direction_lower) if flow_direction_lower is not None else fd
    from . import std_numbers
    std_numbers.touch()
    payload = {
        'schema': 'bridgerepair.annotations/1',
        'summary': summarize_annotations(items),
        'flow_direction': fd,
        'flow_direction_upper': fd_up,
        'flow_direction_lower': fd_lo,
        'flow_offset_rel': [dx_r, dy_r],
        'diagram_state': dict(diagram_state) if isinstance(diagram_state, dict) else {},
        'extension_lines': [ln.to_dict() for ln in (extension_lines or [])],
        'items': [a.to_cad_dict(ref_width_m) for a in items],
    }
    from .history import ANN, versioned
    with versioned(folder, ANN, payload):
        return atomic_write_json(path, payload)
