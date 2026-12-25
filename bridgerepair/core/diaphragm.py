"""橋面板平面圖與橫隔梁配置資料模型（對應圖 3.2-2 橋梁構件編碼規則）。

工程規則：
- 實心板梁（板橋）：預設無橫隔梁，僅繪製橋面板平面圖（仍可手動勾選啟用）。
- T 型梁：預設有橫隔梁，兩端懸臂板（左懸臂、右懸臂）與梁與梁之間皆有橫隔梁。
- I 型梁（預力 PCI／鋼結構 I 梁）：預設有橫隔梁，僅梁與梁之間有橫隔梁（兩端懸臂預設無）。
- 支援任意排數（1～15 排均分配置，含 6 排、7 排、8 排等長跨配置），並保留逐格勾選微調。
- 構件編碼依「圖 3.2-2 橋梁構件編碼平面示意圖」：
  - X 軸：由左至右；Y 軸：里程增加方向（A1 → P1 → … → A2）。
  - 第 s 跨主梁：{s}G1, {s}G2, …（尊重斷面模型主梁編號與擴建分段標註）。
  - 第 s 跨橫隔梁：{s}D{排號}-{由左至右序號}（例 1D1-1, 1D1-2, 1D1-3…；若懸臂有隔梁，最左側懸臂即為 1D1-1）。
  - 第 s 跨橋面板：{s}S{帶號}-{梁間格號}（例 1S1-1, 1S1-2, 1S2-1…；板橋無梁時為 1S1）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .section import (
    KIND_PCI, KIND_SOLID_SLAB, KIND_T_GIRDER, SectionModel, fmt_num, pci_face_width_m, to_float,
)

MIN_DIAPHRAGM_ROWS = 1
MAX_DIAPHRAGM_ROWS = 15

# 相容 v1.6.000/v1.6.001 舊版固定槽位鍵名
LEGACY_SLOT_RATIOS: dict[str, tuple[float, bool]] = {
    'end_start': (0.0, True),
    'q1': (0.25, False),
    't1': (1.0 / 3.0, False),
    'mid': (0.5, False),
    't2': (2.0 / 3.0, False),
    'q3': (0.75, False),
    'end_end': (1.0, True),
}
LEGACY_SLOT_ORDER: tuple[str, ...] = tuple(LEGACY_SLOT_RATIOS.keys())

ROW_COUNT_PRESETS: tuple[tuple[int, str], ...] = (
    (0, '無橫隔梁（板橋）'),
    (2, '2 排（僅兩端）'),
    (3, '3 排（兩端＋跨中）'),
    (4, '4 排（兩端＋三分點）'),
    (5, '5 排（兩端＋四分點）'),
    (6, '6 排（5 等分）'),
    (7, '7 排（6 等分）'),
    (8, '8 排（7 等分）'),
    (9, '9 排（8 等分）'),
    (10, '10 排（9 等分）'),
)

_ROW_KEY_RE = re.compile(r'^r(\d+)$')


@dataclass
class RowDescriptor:
    """單一縱向隔梁排位描述（自動依排數均分沿跨長位置）。"""
    row_key: str         # 'r0', 'r1', ..., 'r{n-1}'
    index: int           # 1-based (1..N)
    y_ratio: float       # 0.0..1.0
    y_m: float           # 沿跨長距離 (m)
    label: str           # 例 'D1 起端 (0m)', 'D2 (5.8m)', 'D7 終端 (35m)'
    is_end: bool = False


BAY_MIN_GAP_M = 0.02      # 梁間淨距小於此值視為緊貼（例：並排箱型梁）


@dataclass
class BayDescriptor:
    """橫向格位（左懸臂、各相鄰主梁之間、擴建縫兩側獨立懸臂、右懸臂）。"""
    bay_id: str          # 'L', '1', '2', ..., 's1R', 's2L', ..., 'R'
    label: str           # '左懸臂', 'G1–G2', 'G3右懸(縫)', 'G4左懸(縫)', '右懸臂'
    x0: float            # 左邊界 x (m)
    x1: float            # 右邊界 x (m)
    is_cantilever: bool = False
    is_joint_gap: bool = False
    is_joint_side: bool = False   # 擴建分離縫側獨立懸臂（左／右側分開勾選，不跨縫相連）
    bay_index: int | None = None  # 1-based interior bay index (1, 2, ...), None for cantilever
    segment_kind: str = ''        # 該格位所屬橋型（供擴建異型段判讀預設值）

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)


@dataclass
class PlanGirder:
    code: str            # 例 '1G1'
    raw_label: str       # 例 'G1'
    x_left: float
    x_right: float
    center_x: float
    width: float
    segment: int = 1
    kind: str = ''


@dataclass
class PlanDiaphragm:
    code: str            # 例 '1D1-1', '1D1-L', '1D3-R'
    row_key: str         # 例 'r0', 'r1', ...
    row_index: int       # 1-based (1, 2, 3...)
    bay_id: str          # 'L', '1', '2', ..., 'R'
    x0: float
    x1: float
    y_ratio: float       # 0.0..1.0
    y_center_m: float    # 沿跨長中心位置 (m)
    thickness_m: float   # 橫隔梁寬度（沿橋長方向厚度）
    height_m: float
    is_end: bool = False
    is_cantilever: bool = False
    tip_m: float = 0.0          # 懸臂隔梁端部高（橫斷面梯形：靠主梁側＝隔梁高，懸臂端部＝tip_m）
    tip_at_left: bool = False   # 懸臂端部在左側（x0）；False＝在右側（x1）


@dataclass
class PlanSlabPanel:
    code: str            # 例 '1S1-1', '1S2-2', 板橋為 '1S1'
    band_index: int      # 1-based along Y
    bay_id: str          # '1', '2', ... or 'ALL'
    x0: float
    x1: float
    y0_m: float
    y1_m: float


@dataclass
class DeckPlanModel:
    span_index: int = 1
    span_count: int = 1
    span_length_m: float = 15.0
    full_width_m: float = 8.5
    net_width_m: float = 7.5
    railing_width_m: float = 0.5
    start_support: str = '橋台 A1'
    end_support: str = '橋台 A2'
    bridge_kind: str = KIND_T_GIRDER
    bridge_kind_label: str = 'T 型梁'
    enabled: bool = True
    row_count: int = 3
    end_width_m: float = 0.25
    mid_width_m: float = 0.20
    height_m: float = 0.60
    cant_tip_m: float = 0.10                  # 懸臂隔梁端部寬（橫斷面梯形端部）
    height_auto: bool = False                 # 預力 I 梁：隔梁高＝GHT－BFT（隔梁底切齊下翼板頂）
    girder_y0_m: float = 0.0                  # 主梁沿跨長起點（橋台端扣背牆寬；橋墩端＝墩中心）
    girder_y1_m: float = 15.0                 # 主梁沿跨長終點
    start_cap_m: float = 0.0                  # 起端支承投影長（橋台：橋座寬；橋墩：短邊投影長／2）
    end_cap_m: float = 0.0
    bays: list[BayDescriptor] = field(default_factory=list)
    girders: list[PlanGirder] = field(default_factory=list)
    active_row_keys: list[str] = field(default_factory=list)
    diaphragms: list[PlanDiaphragm] = field(default_factory=list)
    slab_panels: list[PlanSlabPanel] = field(default_factory=list)
    joints_x: list[tuple[float, float]] = field(default_factory=list)  # (x_start, width)
    pci_flange_mode: str = ''                 # 預力 I 梁仰視基準：'gbf'（梁底寬，主梁用）｜'gtf'（板底寬，橋面板用）｜''（非 PCI）
    note: str = ''

    def to_cad_dict(self) -> dict:
        return {
            'span_index': self.span_index,
            'span_count': self.span_count,
            'span_length_m': round(self.span_length_m, 3),
            'full_width_m': round(self.full_width_m, 3),
            'start_support': self.start_support,
            'end_support': self.end_support,
            'enabled': self.enabled,
            'row_count': self.row_count,
            'end_width_m': round(self.end_width_m, 3),
            'mid_width_m': round(self.mid_width_m, 3),
            'height_m': round(self.height_m, 3),
            'cant_tip_m': round(self.cant_tip_m, 3),
            'height_auto_pci': self.height_auto,
            'girder_y0_m': round(self.girder_y0_m, 3),
            'girder_y1_m': round(self.girder_y1_m, 3),
            'start_cap_m': round(self.start_cap_m, 3),
            'end_cap_m': round(self.end_cap_m, 3),
            'active_rows': list(self.active_row_keys),
            'girders': [
                {
                    'code': g.code,
                    'label': g.raw_label,
                    'x_left_m': round(g.x_left, 3),
                    'x_right_m': round(g.x_right, 3),
                    'center_x_m': round(g.center_x, 3),
                    'width_m': round(g.width, 3),
                    'segment': g.segment,
                }
                for g in self.girders
            ],
            'diaphragms': [
                {
                    'code': d.code,
                    'row_key': d.row_key,
                    'row_index': d.row_index,
                    'bay_id': d.bay_id,
                    'x0_m': round(d.x0, 3),
                    'x1_m': round(d.x1, 3),
                    'length_m': round(max(0.0, d.x1 - d.x0), 3),
                    'y_ratio': round(d.y_ratio, 4),
                    'y_center_m': round(d.y_center_m, 3),
                    'thickness_m': round(d.thickness_m, 3),
                    'height_m': round(d.height_m, 3),
                    'is_end': d.is_end,
                    'is_cantilever': d.is_cantilever,
                    'tip_m': round(d.tip_m, 3),
                    'tip_at_left': d.tip_at_left,
                }
                for d in self.diaphragms
            ],
            'slab_panels': [
                {
                    'code': s.code,
                    'band_index': s.band_index,
                    'bay_id': s.bay_id,
                    'x0_m': round(s.x0, 3),
                    'x1_m': round(s.x1, 3),
                    'y0_m': round(s.y0_m, 3),
                    'y1_m': round(s.y1_m, 3),
                }
                for s in self.slab_panels
            ],
        }


def support_end_label(raw: str, *, upper: bool) -> str:
    """平面圖兩端支承文字：下構橋台寫「A1橋台」（橋墩端另寫帽梁投影）；上構只寫代號「A1」／「P1」。"""
    s = str(raw or '').strip()
    parts = s.split()
    code = parts[-1] if parts else s
    if s.startswith('橋台'):
        tail = s.replace('橋台', '').strip()
        code = tail or s
        return code if upper else (f'{tail}橋台' if tail else s)
    return code if upper else s


def build_row_descriptors(row_count: int, span_length_m: float = 15.0) -> list[RowDescriptor]:
    """依總排數 N（1～15）均分產生各排縱向位置與顯示標籤。"""
    n = max(MIN_DIAPHRAGM_ROWS, min(MAX_DIAPHRAGM_ROWS, int(row_count or 3)))
    L = max(1.0, float(span_length_m or 15.0))
    out: list[RowDescriptor] = []
    if n == 1:
        out.append(RowDescriptor('r0', 1, 0.5, round(L * 0.5, 2), f'D1 跨中 ({fmt_num(L * 0.5, 1)}m)', False))
        return out
    for i in range(n):
        ratio = i / (n - 1)
        ym = round(L * ratio, 2)
        if i == 0:
            lbl = f'D1 起端 (0m)'
            is_end = True
        elif i == n - 1:
            lbl = f'D{n} 終端 ({fmt_num(L, 1)}m)'
            is_end = True
        elif abs(ratio - 0.5) < 1e-6:
            lbl = f'D{i + 1} 跨中 ({fmt_num(ym, 1)}m)'
            is_end = False
        else:
            lbl = f'D{i + 1} ({fmt_num(ym, 1)}m)'
            is_end = False
        out.append(RowDescriptor(f'r{i}', i + 1, ratio, ym, lbl, is_end))
    return out


def default_row_count_for_span(span_length_m: float | None) -> int:
    """依跨徑建議預設橫隔梁排數（約每 5～7m 一排，支援長跨 6～8 排）。"""
    L = float(span_length_m or 0.0)
    if L <= 0 or L <= 16.0:
        return 3
    if L <= 24.0:
        return 4
    if L <= 30.0:
        return 5
    if L <= 36.0:
        return 6
    if L <= 42.0:
        return 7
    return 8


PCI_FLANGE_GBF = 'gbf'   # 預力 I 梁仰視：下翼緣寬 GBF（看主梁底／預設仰視）
PCI_FLANGE_GTF = 'gtf'   # 預力 I 梁仰視：上翼緣寬 GTF（看橋面板底／橋面板分組）
PCI_FLANGE_FACE = 'face'  # 橫隔梁兩端切齊的梁側面：min(GTF, GBF)


def _section_has_pci(sec: SectionModel) -> bool:
    if sec.kind == KIND_PCI:
        return True
    return bool(sec.is_widened and any(sg.kind == KIND_PCI for sg in (sec.segments or ())))


def _pci_girder_width_m(sec: SectionModel, g: dict, pci_flange: str = PCI_FLANGE_GBF) -> float:
    """預力 I 梁於仰視平面圖的顯示寬度：主梁／預設採下翼緣寬 GBF、橋面板分組採上翼緣寬 GTF。"""
    base_w = max(0.15, float(g.get('width_m') or 0.35))
    g_kind = str(g.get('kind') or sec.kind)
    if g_kind != KIND_PCI:
        return base_w
    spec = None
    if sec.is_widened and sec.segments:
        seg_idx = int(g.get('segment') or 1)
        seg = next((sg for sg in sec.segments if sg.index == seg_idx), None)
        if seg is not None:
            spec = seg.pci_spec
    else:
        spec = sec.pci_spec
    if spec and pci_flange == PCI_FLANGE_FACE:
        return pci_face_width_m(spec) or base_w
    if spec:
        key = 'GTF' if str(pci_flange or '').lower() == PCI_FLANGE_GTF else 'GBF'
        val_cm = float(spec.get(key) or 0.0)
        if val_cm > 0:
            return round(val_cm / 100.0, 3)
    return base_w


def infer_pci_flange_mode(group: str = '', anns: list | None = None) -> str:
    """依輸出分組名稱或本圖缺失構件，自動決定預力 I 梁平面圖採 GBF（主梁）或 GTF（橋面板）。"""
    g = str(group or '').strip()
    has_slab_kw = any(k in g for k in ('橋面板', '面板', '板', '版'))
    has_girder_kw = any(k in g for k in ('主梁', '大梁', '橫隔梁', '隔梁', '梁'))
    if has_slab_kw and not has_girder_kw:
        return PCI_FLANGE_GTF
    if has_girder_kw:
        return PCI_FLANGE_GBF
    if anns:
        plan_anns = [a for a in anns if getattr(a, 'view', '') == 'plan']
        if plan_anns:
            slab_hits = 0
            girder_hits = 0
            for a in plan_anns:
                code = str(getattr(a, 'component_code', '') or '').upper()
                loc = str(getattr(a, 'location_text', '') or '')
                if re.search(r'\d+[GD]\d+', code) or any(k in loc for k in ('主梁', '大梁', '隔梁')):
                    girder_hits += 1
                elif re.search(r'\d+S\d+', code) or any(k in loc for k in ('橋面板', '面板', '版', '板')):
                    slab_hits += 1
            if slab_hits > 0 and girder_hits == 0:
                return PCI_FLANGE_GTF
    return PCI_FLANGE_GBF


def _extract_plan_girders(sec: SectionModel, span_index: int, *, pci_flange: str = PCI_FLANGE_GBF) -> list[PlanGirder]:
    raw = sec.flat_girders_cad()
    if not raw:
        return []
    raw_sorted = sorted(raw, key=lambda g: float(g.get('center_x_m') or 0.0))
    out: list[PlanGirder] = []
    for g in raw_sorted:
        cx = float(g.get('center_x_m') or 0.0)
        w = _pci_girder_width_m(sec, g, pci_flange=pci_flange)
        lbl = str(g.get('label') or '').strip() or f'G{len(out) + 1}'
        out.append(PlanGirder(
            code=f'{span_index}{lbl}',
            raw_label=lbl,
            x_left=max(0.0, cx - w / 2.0),
            x_right=cx + w / 2.0,
            center_x=cx,
            width=w,
            segment=int(g.get('segment') or 1),
            kind=str(g.get('kind') or sec.kind),
        ))
    return out


def bay_descriptors_from_section(
    sec: SectionModel,
    span_index: int = 1,
    *,
    pci_flange: str = PCI_FLANGE_GBF,
) -> list[BayDescriptor]:
    """依目前橫斷面模型自動切出橫向格位。

    - 一般單一斷面：左懸臂 (L)、各主梁間格 (1..N-1)、右懸臂 (R)。
    - 擴建分段斷面：依各區段獨立切分，分離縫左右兩側各自成為獨立懸臂格位
      （例 3+2 擴建在 G3~G4 縫處拆為「G3右懸(縫)」與「G4左懸(縫)」），
      絕不跨過分離縫相連，讓兩段橋各自獨立勾選是否有隔梁。
    """
    girders = _extract_plan_girders(sec, span_index, pci_flange=pci_flange)
    full_w = sec.full_width if sec.full_width > 0 else (sec.allocated_width if sec.allocated_width > 0 else 8.5)
    if not girders:
        return []

    if sec.is_widened and sec.segments:
        bays: list[BayDescriptor] = []
        by_seg: dict[int, list[PlanGirder]] = {}
        for g in girders:
            by_seg.setdefault(g.segment, []).append(g)
        n_segs = len(sec.segments)
        bay_idx = 0
        for s_pos, seg in enumerate(sec.segments):
            sg = by_seg.get(seg.index) or []
            if not sg:
                continue
            seg_l = float(seg.x_offset)
            seg_r = float(seg.x_offset + seg.width)
            is_first_seg = s_pos == 0
            is_last_seg = s_pos == n_segs - 1

            # 本段左懸臂（首段為全橋左懸臂 'L'；其餘段為分離縫右側獨立懸臂 's{seg}L'）
            if sg[0].x_left - seg_l > 0.02:
                if is_first_seg:
                    bays.append(BayDescriptor(
                        bay_id='L',
                        label='左懸臂',
                        x0=seg_l,
                        x1=sg[0].x_left,
                        is_cantilever=True,
                        is_joint_side=False,
                        bay_index=None,
                        segment_kind=sg[0].kind,
                    ))
                else:
                    bays.append(BayDescriptor(
                        bay_id=f's{seg.index}L',
                        label=f'{sg[0].raw_label}左懸(縫)',
                        x0=seg_l,
                        x1=sg[0].x_left,
                        is_cantilever=True,
                        is_joint_side=True,
                        bay_index=None,
                        segment_kind=sg[0].kind,
                    ))

            # 本段內部主梁之間格位（絕不跨過擴建縫）
            for i in range(len(sg) - 1):
                g_l, g_r = sg[i], sg[i + 1]
                bay_idx += 1
                bays.append(BayDescriptor(
                    bay_id=str(bay_idx),
                    label=f'{g_l.raw_label}–{g_r.raw_label}',
                    x0=g_l.x_right,
                    x1=max(g_l.x_right, g_r.x_left),
                    is_cantilever=False,
                    is_joint_gap=False,
                    bay_index=bay_idx,
                    segment_kind=g_l.kind,
                ))

            # 本段右懸臂（末段為全橋右懸臂 'R'；其餘段為分離縫左側獨立懸臂 's{seg}R'）
            if seg_r - sg[-1].x_right > 0.02:
                if is_last_seg:
                    bays.append(BayDescriptor(
                        bay_id='R',
                        label='右懸臂',
                        x0=sg[-1].x_right,
                        x1=seg_r,
                        is_cantilever=True,
                        is_joint_side=False,
                        bay_index=None,
                        segment_kind=sg[-1].kind,
                    ))
                else:
                    bays.append(BayDescriptor(
                        bay_id=f's{seg.index}R',
                        label=f'{sg[-1].raw_label}右懸(縫)',
                        x0=sg[-1].x_right,
                        x1=seg_r,
                        is_cantilever=True,
                        is_joint_side=True,
                        bay_index=None,
                        segment_kind=sg[-1].kind,
                    ))
        return bays

    # 一般單一斷面
    bays = []
    if girders[0].x_left > 0.02:
        bays.append(BayDescriptor(
            bay_id='L',
            label='左懸臂',
            x0=0.0,
            x1=girders[0].x_left,
            is_cantilever=True,
            bay_index=None,
            segment_kind=girders[0].kind,
        ))
    bay_idx = 0
    for i in range(len(girders) - 1):
        g_l = girders[i]
        g_r = girders[i + 1]
        bay_idx += 1
        bays.append(BayDescriptor(
            bay_id=str(bay_idx),
            label=f'{g_l.raw_label}–{g_r.raw_label}',
            x0=g_l.x_right,
            x1=max(g_l.x_right, g_r.x_left),
            is_cantilever=False,
            is_joint_gap=False,
            bay_index=bay_idx,
            segment_kind=g_l.kind,
        ))
    if full_w - girders[-1].x_right > 0.02:
        bays.append(BayDescriptor(
            bay_id='R',
            label='右懸臂',
            x0=girders[-1].x_right,
            x1=full_w,
            is_cantilever=True,
            bay_index=None,
            segment_kind=girders[-1].kind,
        ))
    return bays


def _default_bays_for_section(sec: SectionModel, bays: list[BayDescriptor]) -> list[str]:
    """依橋型規則預設勾選格位：
    - 板橋：無
    - T 型梁：兩端懸臂板 ＋ 梁與梁之間
    - I 型梁（預力 PCI / 鋼 I 梁）：僅梁與梁之間
    """
    selected: list[str] = []
    for b in bays:
        if b.is_joint_gap:
            continue
        if b.is_cantilever:
            if b.segment_kind == KIND_T_GIRDER:
                selected.append(b.bay_id)
        else:
            selected.append(b.bay_id)
    return selected


def pci_diaphragm_height_m(sec: SectionModel) -> float | None:
    """預力 I 梁隔梁置於 DoIAPM 處、佔滿梁間，隔梁底切平下翼板 BFT 頂部：高＝GHT－BFT（m）。"""
    specs: list[dict] = []
    if sec.is_widened and sec.segments:
        specs = [dict(sg.pci_spec) for sg in sec.segments if sg.kind == KIND_PCI and sg.pci_spec]
    elif sec.kind == KIND_PCI and sec.pci_spec:
        specs = [dict(sec.pci_spec)]
    vals = []
    for sp in specs:
        try:
            ght = float(sp.get('GHT') or 0)
            bft = float(sp.get('BFT') or 0)
        except (TypeError, ValueError):
            continue
        if ght > bft > 0:
            vals.append((ght - bft) / 100.0)
    return round(max(vals), 3) if vals else None


DEFAULT_CANT_TIP_M = 0.10


def _cant_tip(v, default) -> float:
    """懸臂隔梁端部寬（m）：空白採預設；允許 0（三角形）。"""
    t = to_float(v)
    if t is None:
        t = to_float(default)
    if t is None:
        t = DEFAULT_CANT_TIP_M
    return max(0.0, float(t))


def _tip_is_left(b: BayDescriptor, girders: list[PlanGirder]) -> bool:
    """懸臂格位的端部（遠離主梁的一側）是否在左側。"""
    if not girders:
        return b.bay_id.endswith('L')
    d_left = min(abs(g.x_right - b.x0) for g in girders)
    d_right = min(abs(g.x_left - b.x1) for g in girders)
    return d_right < d_left


def cantilever_diaphragm_profile(x_girder: float, x_tip: float, d_h: float, tip_h: float) -> list[tuple[float, float]]:
    """懸臂隔梁橫斷面梯形（x 沿橫向、y 自橋面板底向下為正）：靠主梁側高 d_h，端部高 tip_h。"""
    tip = max(0.0, min(d_h, tip_h))
    return [(x_girder, 0.0), (x_tip, 0.0), (x_tip, tip), (x_girder, d_h)]


def end_cantilever_diaphragms(plan: 'DeckPlanModel | None', at_start: bool = True) -> list[PlanDiaphragm]:
    """頭（at_start）或尾端排的懸臂隔梁（供橋台／橋墩端橫斷面繪製梯形）。"""
    if plan is None:
        return []
    return [d for d in plan.diaphragms
            if d.is_end and d.is_cantilever and ((d.y_ratio <= 1e-6) == at_start)]


def end_diaphragm_tags(plan: 'DeckPlanModel | None', at_start: bool = True) -> list[tuple[float, float, str]]:
    """橋台端（at_start＝A1／頭端；否則 A2／尾端）頭尾橫隔梁編號：[(x0, x1, code)]，依橫向位置排序。"""
    if plan is None:
        return []
    ends = [d for d in plan.diaphragms if d.is_end]
    if not ends:
        return []
    rows = sorted({d.row_index for d in ends})
    want = rows[0] if at_start else rows[-1]
    if len(rows) == 1:   # 只有一排端隔梁：依 y_ratio 判斷頭／尾
        sel = [d for d in ends if (d.y_ratio <= 0.5) == at_start]
    else:
        sel = [d for d in ends if d.row_index == want]
    return sorted(((float(d.x0), float(d.x1), str(d.code)) for d in sel), key=lambda r: r[0])


def default_diaphragm_spec(
    sec: SectionModel,
    span_length_m: float | None = None,
    *,
    row_count: int | None = None,
) -> dict:
    """依斷面橋型與跨長建立預設橫隔梁設定。"""
    bays = bay_descriptors_from_section(sec)
    is_slab_only = (not bays) or (not sec.is_widened and sec.kind == KIND_SOLID_SLAB)
    L = span_length_m or sec.span_m or 15.0
    gh = sec.girder_height if sec.girder_height > 0 else 0.8
    if sec.is_widened and sec.segments:
        ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
        if ghs:
            gh = max(ghs)
    dh = round(max(0.35, min(gh, gh * 0.8)), 2) if gh > 0 else 0.60
    pci_dh = pci_diaphragm_height_m(sec)
    if pci_dh:
        dh = pci_dh

    if is_slab_only:
        return {
            'v': 2,
            'enabled': False,
            'row_count': 0,
            'rows': [],
            'cells': {},
            'end_width_m': 0.25,
            'mid_width_m': 0.20,
            'height_m': dh,
            'cant_tip_m': DEFAULT_CANT_TIP_M,
            'customized': False,
        }

    rc = max(MIN_DIAPHRAGM_ROWS, min(MAX_DIAPHRAGM_ROWS, int(row_count or default_row_count_for_span(L))))
    rows = [f'r{i}' for i in range(rc)]
    bay_ids = _default_bays_for_section(sec, bays)
    cells = {rk: list(bay_ids) for rk in rows}
    return {
        'v': 2,
        'enabled': True,
        'row_count': rc,
        'rows': rows,
        'cells': cells,
        'end_width_m': 0.25,
        'mid_width_m': 0.20,
        'height_m': dh,
        'cant_tip_m': DEFAULT_CANT_TIP_M,
        'customized': False,
    }


def parse_diaphragm_spec(text: str | dict | None) -> dict | None:
    if isinstance(text, dict):
        return dict(text) if text else None
    s = str(text or '').strip()
    if not s or not s.startswith('{'):
        return None
    try:
        obj = json.loads(s)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    return obj


def format_diaphragm_spec(spec: dict | None) -> str:
    if not spec:
        return ''
    return json.dumps(spec, ensure_ascii=False, separators=(',', ':'))


def _migrate_legacy_rows(rows_raw: list[str], cells_raw: dict) -> tuple[int, list[str], dict[str, list[str]]]:
    """將 v1 舊版固定槽位（end_start/mid/end_end 等）平滑轉換為新版均分排位 r0..r{N-1}。"""
    ordered = [r for r in LEGACY_SLOT_ORDER if r in rows_raw]
    if not ordered:
        return 0, [], {}
    rc = len(ordered)
    new_rows: list[str] = []
    new_cells: dict[str, list[str]] = {}
    for idx, old_k in enumerate(ordered):
        nk = f'r{idx}'
        new_rows.append(nk)
        if isinstance(cells_raw.get(old_k), list):
            new_cells[nk] = list(cells_raw[old_k])
    return rc, new_rows, new_cells


def resolve_diaphragm_spec(sec: SectionModel, raw: str | dict | None, span_length_m: float | None = None) -> dict:
    """解析使用者已存設定；若未設定則自動依目前橋型產出預設值，並相容舊版 v1 槽位。"""
    parsed = parse_diaphragm_spec(raw)
    base = default_diaphragm_spec(sec, span_length_m)
    if parsed is None:
        return base

    bays = bay_descriptors_from_section(sec)
    valid_bays = {b.bay_id for b in bays}
    enabled = bool(parsed.get('enabled', base['enabled']))
    rows_raw = parsed.get('rows') if isinstance(parsed.get('rows'), list) else []
    cells_raw = parsed.get('cells') if isinstance(parsed.get('cells'), dict) else {}

    # 檢查是否為舊版 v1 鍵名（end_start/mid/end_end 等）
    has_legacy = any(r in LEGACY_SLOT_RATIOS for r in rows_raw)
    if has_legacy and not parsed.get('row_count'):
        rc, rows_norm, cells_norm = _migrate_legacy_rows(rows_raw, cells_raw)
    else:
        rc_val = int(round(to_float(parsed.get('row_count')) or 0))
        idx_rows = sorted(
            {int(m.group(1)) for r in rows_raw if (m := _ROW_KEY_RE.match(str(r)))}
        )
        if rc_val <= 0:
            rc_val = max(idx_rows[-1] + 1, len(idx_rows)) if idx_rows else int(base.get('row_count') or 0)
        rc = max(0, min(MAX_DIAPHRAGM_ROWS, rc_val))
        rows_norm = [f'r{i}' for i in idx_rows if 0 <= i < rc]
        if enabled and rc > 0 and not rows_raw:
            rows_norm = [f'r{i}' for i in range(rc)]
        cells_norm = cells_raw

    default_bays = _default_bays_for_section(sec, bays)
    cells: dict[str, list[str]] = {}
    for rk in rows_norm:
        if rk in cells_norm and isinstance(cells_norm[rk], list):
            cells[rk] = [bid for bid in cells_norm[rk] if bid in valid_bays]
        else:
            cells[rk] = list(default_bays)

    return {
        'v': 2,
        'enabled': enabled,
        'row_count': rc if enabled else 0,
        'rows': rows_norm if enabled else [],
        'cells': cells if enabled else {},
        'end_width_m': to_float(parsed.get('end_width_m')) or base['end_width_m'],
        'mid_width_m': to_float(parsed.get('mid_width_m')) or base['mid_width_m'],
        'height_m': to_float(parsed.get('height_m')) or base['height_m'],
        'cant_tip_m': _cant_tip(parsed.get('cant_tip_m'), base.get('cant_tip_m')),
        'customized': bool(parsed.get('customized', True)),
    }


def compute_deck_plan_model(
    sec: SectionModel,
    raw_spec: str | dict | None = None,
    *,
    span_index: int = 1,
    span_count: int = 1,
    span_lengths: list[float] | None = None,
    abut_backwall_m: float = 0.0,
    abut_seat_m: float = 0.0,
    pier_cap_short_m: float = 0.0,
    pci_flange: str = PCI_FLANGE_GBF,
) -> DeckPlanModel:
    """整合橫斷面模型與橫隔梁配置，產出橋面板平面圖繪製與 CAD 用完整幾何＋編碼模型。

    跨長含背牆：橋台端主梁自背牆前緣起算（扣背牆寬）；橋墩端主梁伸至墩中心（短邊投影長一半計入跨長）。
    頭尾橫隔梁切齊主梁端，因此落在橋台橋座或橋墩帽梁投影內。
    預力 I 梁仰視平面圖預設採下翼緣寬 GBF（主梁）；橋面板分組出圖時改採上翼緣寬 GTF。
    """
    sc = max(1, int(span_count or 1))
    si = max(1, min(sc, int(span_index or 1)))
    span_len = _deck_plan_span_length(sec, si, span_lengths)
    has_pci = _section_has_pci(sec)
    flange_mode = (PCI_FLANGE_GTF if str(pci_flange or '').lower() == PCI_FLANGE_GTF else PCI_FLANGE_GBF) if has_pci else ''

    full_w = sec.full_width if sec.full_width > 0 else (sec.allocated_width if sec.allocated_width > 0 else 8.5)
    net_w = sec.net_width if sec.net_width > 0 else max(0.0, full_w - 2.0 * sec.railing_width)
    start_sup = '橋台 A1' if si == 1 else f'橋墩 P{si - 1}'
    end_sup = '橋台 A2' if si >= sc else f'橋墩 P{si}'

    girders = _extract_plan_girders(sec, si, pci_flange=flange_mode or PCI_FLANGE_GBF)
    bays = bay_descriptors_from_section(sec, si, pci_flange=flange_mode or PCI_FLANGE_GBF)
    # 橫隔梁兩端切齊梁側面（Type I＝GTF、Type II～VII＝GBF），不隨平面圖顯示的翼板寬改變
    d_bays = bay_descriptors_from_section(sec, si, pci_flange=PCI_FLANGE_FACE) if has_pci else bays
    bay_map = {b.bay_id: b for b in d_bays}
    spec = resolve_diaphragm_spec(sec, raw_spec, span_len)

    end_w = max(0.10, float(spec.get('end_width_m') or 0.25))
    mid_w = max(0.10, float(spec.get('mid_width_m') or 0.20))
    dh = max(0.20, float(spec.get('height_m') or 0.60))
    pci_dh = pci_diaphragm_height_m(sec)
    if pci_dh:
        dh = pci_dh
    cant_tip = min(dh, _cant_tip(spec.get('cant_tip_m'), DEFAULT_CANT_TIP_M))
    bw = max(0.0, float(abut_backwall_m or 0.0))
    half_cap = max(0.0, float(pier_cap_short_m or 0.0)) / 2.0
    start_is_abut = si == 1
    end_is_abut = si >= sc
    gy0 = bw if start_is_abut else 0.0
    gy1 = span_len - (bw if end_is_abut else 0.0)
    if gy1 - gy0 < 1.0:
        gy0, gy1 = 0.0, span_len
    start_cap = (float(abut_seat_m or 0.0) if start_is_abut else half_cap)
    end_cap = (float(abut_seat_m or 0.0) if end_is_abut else half_cap)
    glen = gy1 - gy0
    row_count = int(spec.get('row_count') or 0)
    enabled = bool(spec.get('enabled')) and bool(girders) and row_count > 0

    active_rows, diaphragms, row_y_list = _plan_diaphragm_rows(
        spec, d_bays, bay_map, girders, enabled=enabled, row_count=row_count, si=si, span_len=span_len,
        gy0=gy0, gy1=gy1, glen=glen, end_w=end_w, mid_w=mid_w, dh=dh, cant_tip=cant_tip)

    # ── 橋面板分帶與編碼（圖 3.2-2：1S1-1, 1S1-2, 1S2-1, 1S2-2 ...）──
    slab_panels = _plan_slab_panels(bays, full_w, girders, gy0, gy1, row_y_list, si,
                                    closed={b.bay_id for b in d_bays if b.width < BAY_MIN_GAP_M})

    joints_x: list[tuple[float, float]] = []
    if sec.is_widened:
        for jp in sec.joint_positions_cad():
            joints_x.append((float(jp['x_start_m']), float(jp['width_m'])))

    note = _deck_plan_note(active_rows, diaphragms, enabled, end_sup, girders, si, slab_panels, span_len,
                           start_sup, sec.is_culvert)
    if flange_mode == PCI_FLANGE_GTF:
        note = f'{note} ｜ 預力I梁仰視：板底寬 GTF（橋面板）'
    elif flange_mode == PCI_FLANGE_GBF:
        note = f'{note} ｜ 預力I梁仰視：梁底寬 GBF（主梁）'

    return DeckPlanModel(
        span_index=si,
        span_count=sc,
        span_length_m=span_len,
        full_width_m=full_w,
        net_width_m=net_w,
        railing_width_m=sec.railing_width,
        start_support=start_sup,
        end_support=end_sup,
        bridge_kind=sec.kind,
        bridge_kind_label=sec.kind_label,
        enabled=enabled,
        row_count=len(active_rows) if enabled else 0,
        end_width_m=end_w,
        mid_width_m=mid_w,
        height_m=dh,
        cant_tip_m=cant_tip,
        height_auto=bool(pci_dh),
        girder_y0_m=gy0,
        girder_y1_m=gy1,
        start_cap_m=start_cap,
        end_cap_m=end_cap,
        bays=bays,
        girders=girders,
        active_row_keys=active_rows,
        diaphragms=diaphragms,
        slab_panels=slab_panels,
        joints_x=joints_x,
        pci_flange_mode=flange_mode,
        note=note,
    )

def _deck_plan_span_length(sec, si, span_lengths):
    """本跨跨長：依各跨長清單（第 si 跨或第 1 跨）、斷面跨徑，否則預設 15 m。"""
    if span_lengths and len(span_lengths) >= si and span_lengths[si - 1] > 0:
        span_len = float(span_lengths[si - 1])
    elif span_lengths and span_lengths[0] > 0:
        span_len = float(span_lengths[0])
    elif sec.span_m and sec.span_m > 0:
        span_len = float(sec.span_m)
    else:
        span_len = 15.0
    return span_len

def _plan_diaphragm_rows(spec, bays, bay_map, girders, *, enabled, row_count, si, span_len, gy0, gy1, glen,
                         end_w, mid_w, dh, cant_tip):
    """依啟用排與各排勾選的梁間格位，產出各排橫隔梁位置與編碼（例 1D1-1）；頭尾排切齊主梁端。"""
    active_rows: list[str] = []
    diaphragms: list[PlanDiaphragm] = []
    row_y_list: list[float] = []

    if enabled:
        row_descs = build_row_descriptors(row_count, span_len)
        active_set = set(spec.get('rows') or [])
        cells = spec.get('cells') or {}
        r_idx = 0
        for rd in row_descs:
            if rd.row_key not in active_set:
                continue
            chosen = [bid for bid in (cells.get(rd.row_key) or []) if bid in bay_map]
            if not chosen:
                continue
            r_idx += 1
            active_rows.append(rd.row_key)
            thick = end_w if rd.is_end else mid_w
            if rd.y_ratio <= 1e-6:
                yc = gy0 + thick / 2.0
            elif rd.y_ratio >= 1.0 - 1e-6:
                yc = max(gy0 + thick / 2.0, gy1 - thick / 2.0)
            else:
                yc = gy0 + glen * rd.y_ratio
            row_y_list.append(yc)
            seq = 0
            for b in bays:
                if b.bay_id not in chosen:
                    continue
                seq += 1
                code = f'{si}D{r_idx}-{seq}'
                diaphragms.append(PlanDiaphragm(
                    code=code,
                    row_key=rd.row_key,
                    row_index=r_idx,
                    bay_id=b.bay_id,
                    x0=b.x0,
                    x1=b.x1,
                    y_ratio=rd.y_ratio,
                    y_center_m=yc,
                    thickness_m=thick,
                    height_m=dh,
                    is_end=rd.is_end,
                    is_cantilever=b.is_cantilever,
                    tip_m=cant_tip if b.is_cantilever else 0.0,
                    tip_at_left=b.is_cantilever and _tip_is_left(b, girders),
                ))
    return active_rows, diaphragms, row_y_list

def _plan_slab_panels(bays, full_w, girders, gy0, gy1, row_y_list, si, closed=frozenset()):
    """橋面板分帶與編碼（圖 3.2-2：1S1-1, 1S1-2, 1S2-1, 1S2-2 ...），以橫隔梁排位置切分。

    closed＝主梁緊貼、看不到橋面板的格位，不編號；其他格位的編號不變。
    """
    slab_panels: list[PlanSlabPanel] = []
    interior_bays = [b for b in bays if not b.is_cantilever and not b.is_joint_gap]
    if not girders or not interior_bays:
        slab_panels.append(PlanSlabPanel(
            code=f'{si}S1',
            band_index=1,
            bay_id='ALL',
            x0=0.0,
            x1=full_w,
            y0_m=gy0,
            y1_m=gy1,
        ))
    else:
        y_cuts = [gy0]
        for yc in sorted(row_y_list):
            if yc > gy0 + 0.35 and yc < gy1 - 0.35:
                y_cuts.append(yc)
        y_cuts.append(gy1)
        for band_i in range(len(y_cuts) - 1):
            y0, y1 = y_cuts[band_i], y_cuts[band_i + 1]
            for b in (b for b in interior_bays if b.bay_id not in closed):
                slab_panels.append(PlanSlabPanel(
                    code=f'{si}S{band_i + 1}-{b.bay_index}',
                    band_index=band_i + 1,
                    bay_id=b.bay_id,
                    x0=b.x0,
                    x1=b.x1,
                    y0_m=y0,
                    y1_m=y1,
                ))
    return slab_panels

def _deck_plan_note(active_rows, diaphragms, enabled, end_sup, girders, si, slab_panels, span_len, start_sup,
                    culvert=False):
    """平面圖說明文字（板橋／停用／各排數量與間距、橋面板區數）。"""
    if not girders:
        note = '箱涵：頂板與底板平面配置' if culvert else '實心板梁（板橋）無橫隔梁，僅繪製橋面板平面配置'
    elif not enabled:
        note = '目前已停用橫隔梁（可勾選上方「設有橫隔梁」或選擇排數啟用）'
    else:
        cant_cnt = sum(1 for d in diaphragms if d.is_cantilever)
        in_cnt = len(diaphragms) - cant_cnt
        sp_m = span_len / max(1, len(active_rows) - 1) if len(active_rows) >= 2 else span_len
        note = (
            f'第 {si} 跨（{start_sup}→{end_sup}，L={fmt_num(span_len, 2)}m）｜'
            f'{len(active_rows)} 排隔梁（間距約 {fmt_num(sp_m, 2)}m）：梁間 {in_cnt} 處'
            + (f' ＋ 懸臂 {cant_cnt} 處' if cant_cnt else '')
            + (f'｜橋面板 {len(slab_panels)} 區' if slab_panels else '')
        )
    return note
