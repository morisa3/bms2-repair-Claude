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

import re
from dataclasses import dataclass, field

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
KIND_PCI = 'pci'
KIND_T_GIRDER = 't_girder'
KIND_STEEL_I = 'steel_i'
KIND_OTHER = 'other'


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
    """格式化浮點數：去掉尾端多餘 0（例：1.50 -> '1.5'，0.0 -> '0'）。"""
    if value is None:
        return ''
    rounded = round(float(value), decimals)
    if abs(rounded) < 1e-9:
        return '0'
    text = f'{rounded:.{decimals}f}'.rstrip('0').rstrip('.')
    return text or '0'


def is_solid_slab(girder_type: str) -> bool:
    """是否為實心板梁（實心板／實心版梁；不含具有多支預鑄主梁的空心／版梁）。"""
    t = str(girder_type or '').strip()
    return bool(re.search(r'實心[板版]|solid\s*slab', t, re.I))


def classify_section_kind(girder_type: str, girder_material: str = '', bridge_code: str = '') -> str:
    """依主梁型式與主梁材質判斷橫斷面種類：
    - solid_slab：實心板梁
    - pci：I型梁 + 預力混凝土（或主梁型式含 PCI／預力I）
    - steel_i：I型梁 + 鋼結構（或主梁型式含鋼I／H型鋼）
    - t_girder：T型梁
    - other：其他
    """
    gt = str(girder_type or '').strip()
    gm = str(girder_material or '').strip()
    if is_solid_slab(gt):
        return KIND_SOLID_SLAB
    if re.search(r'T\s*型|T\s*梁|T\s*樑', gt, re.I):
        return KIND_T_GIRDER
    is_i = bool(re.search(r'I\s*型|I\s*梁|I\s*樑|PCI|工字', gt, re.I))
    if is_i:
        if re.search(r'鋼|steel', gm, re.I) and not re.search(r'鋼筋|預力', gm, re.I):
            return KIND_STEEL_I
        if re.search(r'預力|PC', gm, re.I) or re.search(r'PCI|預力', gt, re.I):
            return KIND_PCI
        # 材質欄尚未填入時，若有鋼字眼於型式判鋼I，否則暫歸 other（待填入材質或手動選）
        if re.search(r'鋼', gt) and not re.search(r'鋼筋', gt):
            return KIND_STEEL_I
        return KIND_OTHER
    return KIND_OTHER


def max_span_from_text(distribution: str = '', length=None, spans=None) -> float | None:
    """從跨數分配（例：'1@35M+1@35.5M'、'2@40M'）或「橋長÷跨數」推算代表跨徑（公尺）。"""
    text = str(distribution or '').strip()
    found: list[float] = []
    if text:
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
    if kind == KIND_SOLID_SLAB:
        return set(SOLID_SLAB_HIDDEN_FIELDS)
    if kind == KIND_T_GIRDER:
        return {'pci_dimensions'}
    if kind == KIND_PCI:
        return {'t_haunch_height'}
    if kind == KIND_STEEL_I:
        return {'t_haunch_height', 'pci_dimensions'}
    gt = str(girder_type or '').upper()
    if 'I' in gt:
        return {'t_haunch_height'}
    if 'T' in gt:
        return {'pci_dimensions'}
    return {'t_haunch_height', 'pci_dimensions'}


@dataclass
class SectionModel:
    """即時繪製橫斷面圖與 CAD 匯出用的完整斷面幾何模型（所有長度單位皆為 m，pci_spec 內部維持表 4 cm）。"""
    kind: str = KIND_OTHER
    girder_type: str = ''
    girder_material: str = ''
    span_m: float | None = None

    full_width: float = 0.0
    net_width: float = 0.0
    railing_width: float = 0.0
    railing_height: float = 0.0
    deck_thickness: float = 0.0

    girder_count: int = 0
    girder_height: float = 0.0
    girder_width: float = 0.0
    cantilever_width: float = 0.0
    inner_slab_width: float = 0.0
    girder_spacing: float = 0.0       # 中心距 = girder_width + inner_slab_width
    t_haunch_height: float = 0.0      # T 梁 45° 斜板高 (m)
    pci_spec: dict[str, float | str] | None = None

    allocated_width: float = 0.0
    width_diff: float = 0.0           # allocated_width - full_width (>0 代表超出全寬)
    exceeds_full_width: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def kind_label(self) -> str:
        return {
            KIND_SOLID_SLAB: '實心板梁（板橋）',
            KIND_PCI: '預力混凝土 I 型梁（PCI）',
            KIND_T_GIRDER: 'T 型梁',
            KIND_STEEL_I: '鋼結構 I 型梁',
            KIND_OTHER: self.girder_type or '一般斷面',
        }.get(self.kind, self.girder_type or '一般斷面')

    @property
    def is_width_defined(self) -> bool:
        return self.girder_count > 0 and (self.girder_width > 0 or self.cantilever_width > 0 or self.inner_slab_width > 0)

    def to_cad_dict(self) -> dict:
        out: dict = {
            'kind': self.kind,
            'kind_label': self.kind_label,
            'girder_type': self.girder_type,
            'girder_material': self.girder_material,
            'span_m': self.span_m,
            'full_width': self.full_width,
            'net_width': self.net_width,
            'railing_width': round(self.railing_width, 3),
            'railing_height': self.railing_height,
            'deck_thickness': self.deck_thickness,
        }
        if self.kind == KIND_SOLID_SLAB:
            return out
        out.update({
            'girder_count': self.girder_count,
            'girder_height': self.girder_height,
            'girder_width': self.girder_width,
            'cantilever_width': self.cantilever_width,
            'inner_slab_width': self.inner_slab_width,
            'girder_spacing': round(self.girder_spacing, 3),
            'allocated_width': round(self.allocated_width, 3),
            'exceeds_full_width': self.exceeds_full_width,
        })
        hidden = hidden_section_fields(self.kind, self.girder_type)
        if 't_haunch_height' not in hidden:
            out['t_haunch_height'] = self.t_haunch_height
        if 'pci_dimensions' not in hidden:
            out['pci_spec_cm'] = dict(self.pci_spec) if self.pci_spec else None
        return out


def compute_section_model(values: dict) -> SectionModel:
    """由總表欄位值字典（程式欄位鍵名 → 值）計算完整斷面模型與全寬檢核。"""
    gt = str(values.get('girder_type') or '').strip()
    gm = str(values.get('girder_material') or '').strip()
    code = str(values.get('code') or '').strip()
    kind = classify_section_kind(gt, gm, code)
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
    rail_h = to_float(values.get('railing')) or 0.0
    deck_t = to_float(values.get('deck')) or 0.0

    raw_cnt = to_float(values.get('girder_count'))
    g_cnt = int(round(raw_cnt)) if (raw_cnt is not None and raw_cnt >= 0) else 0
    g_h = to_float(values.get('girder_height')) or 0.0
    g_w = to_float(values.get('girder_width')) or 0.0
    cant_w = to_float(values.get('cantilever_width')) or 0.0
    inner_w = to_float(values.get('inner_slab_width')) or 0.0
    spacing = to_float(values.get('girder_spacing')) or 0.0
    t_haunch = to_float(values.get('t_haunch_height')) or 0.0

    if kind == KIND_SOLID_SLAB:
        g_cnt = 0
        g_h = 0.0
        g_w = 0.0

    # PCI 尺寸解析或依跨徑推算
    pci_spec = parse_pci_dimensions(str(values.get('pci_dimensions') or ''))
    if kind == KIND_PCI:
        if pci_spec is None and g_h > 0:
            pci_spec = build_pci_spec(span_m, g_h)
        elif pci_spec is not None and g_h > 0:
            pci_spec['GHT'] = round(g_h * 100.0, 1)
        if pci_spec is not None and g_w <= 0:
            g_w = round(float(pci_spec.get('GTF', 0)) / 100.0, 3)

    # 梁與梁間距 <-> 梁與梁間板寬 互算
    if spacing > 0 and inner_w <= 0 and g_w > 0:
        inner_w = max(0.0, round(spacing - g_w, 3))
    elif inner_w > 0 and g_w > 0:
        spacing = round(g_w + inner_w, 3)
    elif spacing > 0 and inner_w > 0:
        pass
    elif g_w > 0 and g_cnt > 1:
        spacing = round(g_w + inner_w, 3)

    warnings: list[str] = []
    allocated = 0.0
    width_diff = 0.0
    exceeds = False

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
            if cant_w > 0 and t_haunch > cant_w + 1e-6:
                warnings.append(f'外側 45° 斜板水平投影 ({t_haunch:.2f} m) 超過懸臂板寬 ({cant_w:.2f} m)')
        if kind == KIND_PCI and pci_spec is not None:
            ght = float(pci_spec.get('GHT', 0))
            flanges_sum = (float(pci_spec.get('TFT', 0)) + float(pci_spec.get('H1', 0)) +
                           float(pci_spec.get('H2', 0)) + float(pci_spec.get('H3', 0)) +
                           float(pci_spec.get('BFT', 0)))
            if ght > 0 and ght <= flanges_sum:
                warnings.append(f'PCI 大梁高度 GHT ({ght:.0f} cm) 小於上下翼板與斜坡總高 ({flanges_sum:.0f} cm)')

    return SectionModel(
        kind=kind,
        girder_type=gt,
        girder_material=gm,
        span_m=span_m,
        full_width=full_w,
        net_width=net_w,
        railing_width=rail_w,
        railing_height=rail_h,
        deck_thickness=deck_t,
        girder_count=g_cnt,
        girder_height=g_h,
        girder_width=g_w,
        cantilever_width=cant_w,
        inner_slab_width=inner_w,
        girder_spacing=spacing,
        t_haunch_height=t_haunch,
        pci_spec=pci_spec,
        allocated_width=allocated,
        width_diff=width_diff,
        exceeds_full_width=exceeds,
        warnings=warnings,
    )
