"""橋墩與防落設施設計資料模型（下構立面圖繪製與 CAD 輸出）。

橋墩型式（對應公路橋梁管理系統 16.3 橋墩型式）：
1. 樁排架式（PIER_PILE_BENT）：水平帽梁 ＋ 多支排樁（可選橫繫梁）
2. (單)柱式（PIER_SINGLE_COL）：T 型斜肩帽梁（或平底帽梁）＋ 單支墩柱 ＋ 基礎
3. (多)柱式（PIER_MULTI_COL）：水平帽梁 ＋ 多支墩柱（預設 2 支）＋ 基礎
4. 牆(壁)式（PIER_WALL）：墩牆 ＋ 選配帽梁 ＋ 基礎

防落設施（剪力榫／止震塊）：
- 勾選「設有防落設施」後啟用。
- 梁間防落：位於相鄰主梁間的帽梁頂面，寬度預設為「梁與梁間板寬」（inner_slab_width），可手動覆寫寬與高。
- 懸臂端防落：勾選「左懸臂端有防落」／「右懸臂端有防落」後，可分別手動輸入寬與高；寬度由橋面外緣往主梁計算。
- 側面長度（順橋向）各位置可分別輸入：橋台自橋座（B2）外緣、橋墩自帽梁短邊外緣往內計算。
- 板橋（沒有主梁）不設防落。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace

from .section import KIND_PCI, SectionModel, fmt_num, to_float

PIER_PILE_BENT = '樁排架式'
PIER_SINGLE_COL = '(單)柱式'
PIER_MULTI_COL = '(多)柱式'
PIER_WALL = '牆(壁)式'

DOUBLE_ROW_TYPES: tuple[str, ...] = (PIER_PILE_BENT, PIER_MULTI_COL)     # 可設順橋向第二排

PIER_TYPES: tuple[str, ...] = (
    PIER_PILE_BENT,
    PIER_SINGLE_COL,
    PIER_MULTI_COL,
    PIER_WALL,
)

_NUM_RE = re.compile(r'(\d+(?:\.\d+)?)')


def normalize_pier_type(raw: str | None) -> str:
    """將 BMS2 橋墩型式字串或人工輸入正規化為 4 種標準橋墩型式之一。"""
    s = str(raw or '').strip()
    if not s:
        return PIER_SINGLE_COL
    if '樁' in s or '排架' in s:
        return PIER_PILE_BENT
    if '牆' in s or '壁' in s:
        return PIER_WALL
    if ('多' in s and '柱' in s) or any(k in s for k in ('多柱', '雙柱', '二柱', '三柱', '框架', '門架', '排柱')):
        return PIER_MULTI_COL
    if '單柱' in s or '柱' in s or 'T型' in s or 'T形' in s:
        return PIER_SINGLE_COL
    return PIER_SINGLE_COL


def parse_clearance_m(text: str | None) -> float | None:
    """從梁下淨高字串（如 '2.4' 或 'P01=3.20\\nP02=3.50'）取代表淨高值（m）。"""
    s = str(text or '').strip()
    if not s or s in ('無', '無法量測'):
        return None
    nums: list[float] = []
    for line in s.splitlines():
        if '=' in line:
            _, rhs = line.split('=', 1)
            m = _NUM_RE.search(rhs)
        else:
            m = _NUM_RE.search(line)
        if m:
            try:
                v = float(m.group(1))
                if 0.3 <= v <= 60.0:
                    nums.append(v)
            except ValueError:
                pass
    if not nums:
        return None
    return round(sum(nums) / len(nums), 2)


@dataclass
class PierShaft:
    """單支墩柱／排樁／墩牆幾何（X 座標以全橋左緣為 0）。"""
    index: int
    x_left: float
    x_right: float
    center_x: float
    width: float
    height: float


@dataclass
class AntiFallBlock:
    """單座防落設施（剪力榫／止震塊）幾何（坐落於帽梁頂面）。"""
    position: str        # 'inner', 'left_cant', 'right_cant'
    label: str           # 例 'G1–G2', '左懸臂端', '右懸臂端'
    x_left: float
    x_right: float
    center_x: float
    width: float
    height: float
    length: float = 0.35      # 側面長度（順橋向，m）
    uses_default_slab_width: bool = False
    clear_gap_m: float | None = None
    exceeds_gap: bool = False
    no: int = 0               # 編號：與主梁相同，由 A1 往 A2 看自左起算（A1-1、P1-2…），圖面左右對調時不變


@dataclass
class PierBearing:
    """主梁底支承墊（連接主梁與帽梁）。"""
    girder_label: str
    center_x: float
    width: float
    height: float


@dataclass
class PierModel:
    pier_type: str = PIER_SINGLE_COL
    span_count: int = 1
    pier_count: int = 0
    full_width_m: float = 8.5
    cap_x_left: float = 0.0
    cap_width_m: float = 8.5          # 帽梁長邊投影長（橫橋向，預設＝全寬）
    cap_short_m: float = 1.20         # 帽梁短邊投影長（順橋向，預設＝橋台 B2／B2+B3 × 2）
    cap_short_auto: bool = True
    cap_height_m: float = 0.80        # 帽梁總高（分上／下帽梁時＝兩者合計）
    cap_end_height_m: float = 0.55
    cap_split: bool = False           # 帽梁分上（窄）、下（寬）兩段：長邊相同，短邊投影不同
    lower_cap_short_m: float = 0.0    # 下帽梁短邊投影長（cap_short_m 為上帽梁）
    lower_cap_height_m: float = 0.0
    has_cap_beam: bool = True
    pier_height_m: float = 3.0
    bearing_height_m: float = 0.15
    col_count: int = 1
    col_rows: int = 1                 # 多柱式／樁排架式排數：1＝單排、2＝雙排（順橋向）
    row_spacing_m: float = 0.0        # 雙排柱縱向中心距（順橋向，m）
    shaft_long_m: float = 0.0         # 墩身順橋向寬度（單排墩柱、牆式；0＝未輸入，以帽梁短邊 60% 示意）
    col_width_m: float = 1.20
    col_spacing_m: float = 0.0
    has_footing: bool = True
    has_tie_beam: bool = False
    shafts: list[PierShaft] = field(default_factory=list)
    bearings: list[PierBearing] = field(default_factory=list)
    has_anti_fall: bool = False
    inner_af_enabled: bool = True
    default_inner_af_width_m: float = 0.0
    inner_af_width_m: float = 0.0
    inner_af_height_m: float = 0.40
    left_cant_af_enabled: bool = False
    left_cant_af_width_m: float = 0.30
    left_cant_af_height_m: float = 0.40
    right_cant_af_enabled: bool = False
    right_cant_af_width_m: float = 0.30
    right_cant_af_height_m: float = 0.40
    anti_fall_blocks: list[AntiFallBlock] = field(default_factory=list)
    break_h_on: bool = False          # 水平截斷線（墩身截斷、省略基礎）
    break_h_m: float = 1.5            # 截斷位置：帽梁底以下（m）
    break_v_on: bool = False          # 垂直截斷線（保留左側）
    break_v_m: float = 4.25           # 截斷位置：距左緣（m）
    cut_base_m: float = 0.0           # 繪圖工作的折斷：圖面底比原本的 z＝0 高多少（標註高度不隨折斷改變）
    warnings: list[str] = field(default_factory=list)
    note: str = ''

    @property
    def drawn_shaft_h(self) -> float:
        """圖面上畫出的墩身高度。"""
        return min(self.pier_height_m, self.break_h_m) if self.break_h_on else self.pier_height_m

    @property
    def drawn_foot_h(self) -> float:
        return PIER_FOOT_H if self.has_footing and not self.break_h_on else 0.0

    @property
    def upper_cap_height_m(self) -> float:
        return self.cap_height_m - (self.lower_cap_height_m if self.cap_split else 0.0)

    @property
    def max_cap_short_m(self) -> float:
        return max(self.cap_short_m, self.lower_cap_short_m) if self.cap_split else self.cap_short_m

    def mirrored(self) -> 'PierModel':
        """背面立面：以橋寬中線左右對調墩柱、支承與防落（帽梁置中不變；垂直截斷仍保留圖面左側）。"""
        fw = self.full_width_m

        def flip(it, **kw):
            return replace(it, center_x=fw - it.center_x, **kw)

        def flip_box(it, **kw):
            return flip(it, x_left=fw - it.x_right, x_right=fw - it.x_left, **kw)

        return replace(
            self,
            cap_x_left=fw - self.cap_x_left - self.cap_width_m,
            shafts=[flip_box(s) for s in reversed(self.shafts)],
            bearings=[flip(b) for b in reversed(self.bearings)],
            anti_fall_blocks=mirror_blocks_x(self.anti_fall_blocks, fw),
        )

    def side_caps(self, top_half: float | None = None) -> list[tuple[float, float]]:
        """側視圖（順橋向）帽梁由上而下的 [(半寬, 高)]；未設帽梁回傳空清單。"""
        if not self.has_cap_beam:
            return []
        out = [(top_half or self.cap_short_m / 2.0, self.upper_cap_height_m)]
        if self.cap_split:
            out.append((self.lower_cap_short_m / 2.0, self.lower_cap_height_m))
        return out

    @property
    def side_shaft_is_real(self) -> bool:
        """順橋向墩柱寬是否為實際輸入值（排樁與雙排柱用樁徑／柱徑；其餘順橋向尺寸未知，以帽梁寬 60% 示意）。"""
        return self.pier_type == PIER_PILE_BENT or self.col_rows >= 2 or self.shaft_long_m > 0

    def side_shafts(self, bottom_half: float | None = None) -> list[tuple[float, float]]:
        """側視圖墩柱／排樁相對橋墩中心的 [(x0, x1)]。"""
        if not self.side_shaft_is_real:
            half = 0.6 * (bottom_half or (self.lower_cap_short_m if self.cap_split else self.cap_short_m) / 2.0)
            return [(-half, half)]
        if self.shaft_long_m > 0 and self.col_rows < 2 and self.pier_type != PIER_PILE_BENT:
            return [(-self.shaft_long_m / 2.0, self.shaft_long_m / 2.0)]
        half = self.col_width_m / 2.0
        centers = (-self.row_spacing_m / 2.0, self.row_spacing_m / 2.0) if self.col_rows >= 2 else (0.0,)
        return [(c - half, c + half) for c in centers]

    def to_cad_dict(self) -> dict:
        return {
            'pier_type': self.pier_type,
            'span_count': self.span_count,
            'pier_count': self.pier_count,
            'full_width_m': round(self.full_width_m, 3),
            'cap_beam': {
                'enabled': self.has_cap_beam,
                'x_left_m': round(self.cap_x_left, 3),
                'width_m': round(self.cap_width_m, 3),
                'long_projection_m': round(self.cap_width_m, 3),
                'short_projection_m': round(self.cap_short_m, 3),
                'height_m': round(self.cap_height_m, 3),
                'split': self.cap_split,
                'upper_height_m': round(self.upper_cap_height_m, 3),
                'lower_height_m': round(self.lower_cap_height_m, 3),
                'lower_short_projection_m': round(self.lower_cap_short_m, 3),
                'end_height_m': round(self.cap_end_height_m, 3),
                'tapered': self.pier_type == PIER_SINGLE_COL and self.cap_end_height_m < self.cap_height_m - 1e-3,
            },
            'pier_height_m': round(self.pier_height_m, 3),
            'bearing_height_m': round(self.bearing_height_m, 3),
            'col_count': self.col_count,
            'col_rows': self.col_rows,
            'row_spacing_m': round(self.row_spacing_m, 3),
            'shaft_long_m': round(self.shaft_long_m, 3),
            'col_width_m': round(self.col_width_m, 3),
            'col_spacing_m': round(self.col_spacing_m, 3),
            'has_footing': self.has_footing,
            'has_tie_beam': self.has_tie_beam,
            'shafts': [
                {
                    'index': s.index,
                    'x_left_m': round(s.x_left, 3),
                    'x_right_m': round(s.x_right, 3),
                    'center_x_m': round(s.center_x, 3),
                    'width_m': round(s.width, 3),
                    'height_m': round(s.height, 3),
                }
                for s in self.shafts
            ],
            'break_lines': {
                'horizontal_on': self.break_h_on, 'horizontal_below_cap_m': round(self.break_h_m, 3),
                'vertical_on': self.break_v_on, 'vertical_x_m': round(self.break_v_m, 3),
            },
            'anti_fall': {
                'enabled': self.has_anti_fall,
                'inner_enabled': self.inner_af_enabled,
                'default_inner_width_m': round(self.default_inner_af_width_m, 3),
                'inner_width_m': round(self.inner_af_width_m, 3),
                'inner_height_m': round(self.inner_af_height_m, 3),
                'left_cant_enabled': self.left_cant_af_enabled,
                'left_cant_width_m': round(self.left_cant_af_width_m, 3),
                'left_cant_height_m': round(self.left_cant_af_height_m, 3),
                'right_cant_enabled': self.right_cant_af_enabled,
                'right_cant_width_m': round(self.right_cant_af_width_m, 3),
                'right_cant_height_m': round(self.right_cant_af_height_m, 3),
                'blocks': [
                    {
                        'position': b.position,
                        'label': b.label,
                        'x_left_m': round(b.x_left, 3),
                        'x_right_m': round(b.x_right, 3),
                        'center_x_m': round(b.center_x, 3),
                        'width_m': round(b.width, 3),
                        'height_m': round(b.height, 3),
                        'length_m': round(b.length, 3),
                        'uses_default_slab_width': b.uses_default_slab_width,
                    }
                    for b in self.anti_fall_blocks
                ],
            },
        }


def pier_view_break(pier: PierModel, below_cap_m: float) -> PierModel:
    """繪圖工作與出圖的折斷：只畫帽梁底以下 below_cap_m；0 或墩身沒有更長時不變。"""
    if below_cap_m <= 0 or below_cap_m >= pier.drawn_shaft_h - 1e-6:
        return pier
    base = pier.drawn_foot_h + pier.drawn_shaft_h
    return replace(pier, break_h_on=True, break_h_m=below_cap_m, cut_base_m=round(base - below_cap_m, 6))


def mirror_blocks_x(blocks, full_width_m: float) -> list:
    """防落設施以橋寬中線左右對調（由左至右重新排列，左右懸臂端互換）。"""
    fw = float(full_width_m)
    swap = {'left_cant': 'right_cant', 'right_cant': 'left_cant'}
    return [replace(b, x_left=fw - b.x_right, x_right=fw - b.x_left, center_x=fw - b.center_x,
                    position=swap.get(b.position, b.position)) for b in reversed(list(blocks or []))]


def pier_face_info(pier_no: int, back: bool, span_count: int) -> tuple[int, str, str]:
    """橋墩立面圖正／背面 → (對應橋跨, 觀看位置, 墩號)。

    正面由前一座支承看向本墩（P2：P1→P2，S2 側）；背面由後一座支承看回本墩（P2：P3→P2，S3 側）。
    """
    n = max(1, int(pier_no or 1))
    if back:
        return n + 1, ('A2' if n + 1 >= span_count else f'P{n + 1}'), f'P{n}'
    return n, ('A1' if n == 1 else f'P{n - 1}'), f'P{n}'


def pier_face_name(pier_no: int, face) -> str:
    """橋墩立面圖墩身中央的名稱（製圖區與出圖共用）。"""
    return f'P{max(1, int(pier_no or 1))}橋墩-{PIER_FACE_NAMES.get(face) or ("背面" if face else "正面")}'


PIER_FACE_NAMES = {'front': '正面', 'back': '背面', 'left': '左側', 'right': '右側'}
PIER_FOOT_H = 0.55              # 立面、側視圖的基礎高度（示意）
PIER_FOOT_PAD_M = 0.45          # 側視圖基礎比墩身多出的寬度


def pier_side_info(pier_no: int, side: str, span_count: int) -> tuple[int, int, str, str]:
    """橋墩側視圖 → (圖左的橋跨, 圖右的橋跨, 圖左方向的支承, 圖右方向的支承)；由左側看時 A2 方向在圖左，與橋跨側視圖相同。"""
    n = max(1, int(pier_no or 1))
    ends = (n, 'A1' if n == 1 else f'P{n - 1}'), (n + 1, 'A2' if n + 1 >= span_count else f'P{n + 1}')
    (ls, ln), (rs, rn) = ends if side == 'right' else ends[::-1]
    return ls, rs, ln, rn


def pier_side_over(pier: 'PierModel') -> float:
    """側視圖中，橋墩最外緣以外再畫的長度（基礎外伸＋主梁一小段）。"""
    half = pier_side_half(pier)
    return max(half + (PIER_FOOT_PAD_M if pier.has_footing and not pier.break_h_on else 0.0), 0.6) + 0.5 - half


def pier_label_room(pier: 'PierModel', full_w: float) -> tuple[float, float]:
    """墩身名稱的 (中心 x, 可用寬度)：中央在墩柱上取柱寬，在兩柱之間取柱間淨距。"""
    cx = min(full_w, pier.full_width_m) / 2.0
    shafts = sorted((s.x_left, min(s.x_right, full_w)) for s in pier.shafts if s.x_left < full_w)
    for a, b in [*shafts, *((l[1], r[0]) for l, r in zip(shafts, shafts[1:]))]:
        if a <= cx <= b:
            return ((a + b) / 2.0, b - a)
    return cx, full_w


def side_anti_fall(blocks, face: str = '') -> tuple[float, float, bool] | None:
    """側視圖的防落 (側面長度, 高度, 是否被主梁遮住)：有懸臂端防落時看得到（實線），只有梁間時在主梁後方（虛線）。

    face（橋跨側視圖）：'left'／'right' 只有該側懸臂端看得到；'inner'＝內側主梁面，一律虛線。
    """
    blocks = list(blocks or [])
    seen = [b for b in blocks if b.position != 'inner' and face in ('', b.position.replace('_cant', ''))]
    use = seen or [b for b in blocks if b.position == 'inner'] or blocks
    if not use:
        return None
    return max(b.length for b in use), max(b.height for b in use), not seen


def side_view_face(plan, side: str, girder_code: str = '') -> str:
    """橋跨側視圖看到的是哪一面：最外側主梁的外側＝'left'／'right'，其餘主梁面＝'inner'。"""
    girders = sorted(getattr(plan, 'girders', None) or [], key=lambda g: g.center_x)
    if girder_code and girders:
        outer = girders[0] if side == 'left' else girders[-1]
        if girder_code.lstrip('0123456789') != outer.code.lstrip('0123456789'):
            return 'inner'
    return side


def pier_side_af_spans(pier: PierModel | None, plan, face: str, girder_h_m: float, top_half_m: float) -> tuple[float, float, bool] | None:
    """橋跨側視圖橋墩防落 (側面長, 高, 是否虛線)：自帽梁短邊外緣往墩中心，每側最多到墩中心。"""
    af = side_anti_fall(pier.anti_fall_blocks, face) if pier is not None and girder_h_m > 0 else None
    if af is None:
        return None
    d_used = (min(float(plan.height_m or 0.0), girder_h_m) or girder_h_m) if plan.enabled else 0.0
    return min(af[0], top_half_m), min(af[1], max_anti_fall_height(girder_h_m, pier.bearing_height_m, d_used)), af[2]


def pier_side_half(pier: PierModel | None) -> float:
    """側視圖橋墩最外緣半寬（下帽梁或雙排樁可能寬於上帽梁）。"""
    if pier is None:
        return 0.0
    return max([h for h, _t in pier.side_caps()] + [x1 for _x0, x1 in pier.side_shafts()])


def max_anti_fall_height(girder_h_m: float, bearing_h_m: float, diaphragm_h_m: float = 0.0) -> float:
    """防落＋端橫隔梁總高不超過梁高＋支承高：回傳防落可用高度上限（m，最小 0.10）。"""
    avail = float(girder_h_m or 0.0) + float(bearing_h_m or 0.0) - max(0.0, float(diaphragm_h_m or 0.0))
    return round(max(0.10, avail), 3)


def girder_bottom_width_m(sec: SectionModel, g: dict | None = None) -> float:
    """主梁底寬（m）：預力 I 梁＝下翼板寬 GBF，其他梁型＝梁寬。支承預設寬與此同寬，防落緊貼此寬。"""
    gw = float((g or {}).get('width_m') or sec.girder_width or 0.35)
    kind = (g or {}).get('kind') or sec.kind
    if kind != KIND_PCI:
        return gw
    spec = None
    if sec.is_widened and g is not None:
        seg = next((sg for sg in sec.segments if sg.index == g.get('segment')), None)
        spec = seg.pci_spec if seg is not None else None
    else:
        spec = sec.pci_spec
    try:
        gbf = float((spec or {}).get('GBF') or 0) / 100.0
    except (TypeError, ValueError):
        gbf = 0.0
    return round(gbf, 3) if gbf > 0 else gw


def default_inner_anti_fall_width(sec: SectionModel) -> float:
    """梁間防落預設寬度＝梁與梁間板寬（若未填則由主梁淨距計算）。"""
    if not sec.is_widened and sec.kind == KIND_PCI and sec.girder_spacing > 0:
        return round(max(0.0, sec.girder_spacing - girder_bottom_width_m(sec)), 3)   # 緊貼下翼板
    if not sec.is_widened:
        if sec.inner_slab_width > 0:
            return round(sec.inner_slab_width, 3)
        if sec.girder_spacing > sec.girder_width > 0:
            return round(sec.girder_spacing - sec.girder_width, 3)
    girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
    gaps: list[float] = []
    for i in range(len(girders) - 1):
        gl, gr = girders[i], girders[i + 1]
        if gl.get('segment') != gr.get('segment'):
            continue
        w_l = girder_bottom_width_m(sec, gl)
        w_r = girder_bottom_width_m(sec, gr)
        gap = (float(gr['center_x_m']) - w_r / 2.0) - (float(gl['center_x_m']) + w_l / 2.0)
        if gap > 0.05:
            gaps.append(gap)
    if gaps:
        return round(gaps[0], 3)
    return 0.0


def default_lower_cap_short_m(upper_short_m: float, col_rows: int, row_spacing_m: float, col_width_m: float) -> float:
    """下帽梁短邊投影預設：較上帽梁兩側各寬 0.3 m；雙排時至少包住兩排外緣再各加 0.15 m。"""
    w = float(upper_short_m) + 0.60
    if col_rows >= 2:
        w = max(w, float(row_spacing_m) + float(col_width_m) + 0.30)
    return round(w, 2)


AF_LENGTH_M = 0.35          # 防落側面長度（順橋向）預設值

# 防落位置與寬高的設計參數（橋墩、橋台共用同一組欄位）
ANTI_FALL_KEYS = (
    'inner_af_enabled', 'inner_af_width_m', 'inner_af_height_m', 'inner_af_length_m',
    'left_cant_af_enabled', 'left_cant_af_width_m', 'left_cant_af_height_m', 'left_cant_af_length_m',
    'right_cant_af_enabled', 'right_cant_af_width_m', 'right_cant_af_height_m', 'right_cant_af_length_m',
)


def default_pier_spec(
    sec: SectionModel,
    *,
    site_pier_type: str = '',
    clearance_m: float | None = None,
    has_anti_fall_hint: bool = False,
) -> dict:
    """依斷面全寬、基本資料橋墩型式與梁下淨高建立預設橋墩設計參數。"""
    full_w = sec.full_width if sec.full_width > 0 else (sec.allocated_width if sec.allocated_width > 0 else 8.5)
    ptype = normalize_pier_type(site_pier_type)
    pier_h = round(max(1.2, min(15.0, float(clearance_m))), 2) if (clearance_m and clearance_m > 0) else 3.0

    if ptype == PIER_PILE_BENT:
        col_count = max(3, min(8, int(round(full_w / 2.2))))
        col_w = 0.60
        cap_h, cap_end_h = 0.70, 0.70
        has_footing = False
        has_tie_beam = False
    elif ptype == PIER_MULTI_COL:
        col_count = 2 if full_w <= 12.0 else 3
        col_w = 0.90
        cap_h, cap_end_h = 0.85, 0.85
        has_footing = True
        has_tie_beam = False
    elif ptype == PIER_WALL:
        col_count = 1
        col_w = round(max(1.5, full_w - 0.6), 2)
        cap_h, cap_end_h = 0.65, 0.65
        has_footing = True
        has_tie_beam = False
    else:  # PIER_SINGLE_COL
        col_count = 1
        col_w = round(max(1.0, min(2.2, full_w * 0.16)), 2)
        cap_h, cap_end_h = 0.95, 0.55
        has_footing = True
        has_tie_beam = False

    return {
        'v': 1,
        'pier_type': ptype,
        'cap_width_m': round(full_w, 2),
        'cap_short_m': '',        # 留空＝橋台 B2（或 B2+B3）× 2
        'cap_height_m': cap_h,    # 分上／下帽梁時為上帽梁高
        'cap_split': False,
        'lower_cap_short_m': '',  # 留空＝依上帽梁與樁排寬自動
        'lower_cap_height_m': 0.80,
        'cap_end_height_m': cap_end_h,
        'has_cap_beam': True,
        'pier_height_m': pier_h,
        'bearing_height_m': 0.15,
        'col_count': col_count,
        'col_rows': 1,
        'row_spacing_m': 0.0,
        'shaft_long_m': '',       # 墩身順橋向寬度；留空＝帽梁短邊 60%（示意）
        'col_width_m': col_w,
        'col_spacing_m': 0.0,  # 0 = 依帽梁寬自動均分
        'has_footing': has_footing,
        'has_tie_beam': has_tie_beam,
        'has_anti_fall': bool(has_anti_fall_hint),
        'inner_af_enabled': True,
        'inner_af_width_m': '',   # 留空＝預設使用梁與梁間板寬
        'inner_af_height_m': 0.40,
        'inner_af_length_m': AF_LENGTH_M,
        'left_cant_af_enabled': False,
        'left_cant_af_width_m': 0.30,
        'left_cant_af_height_m': 0.40,
        'left_cant_af_length_m': AF_LENGTH_M,
        'right_cant_af_enabled': False,
        'right_cant_af_width_m': 0.30,
        'right_cant_af_height_m': 0.40,
        'right_cant_af_length_m': AF_LENGTH_M,
        'break_h_on': False,      # 水平截斷線：墩身於帽梁底下 break_h_m 處截斷（省略基礎）
        'break_h_m': '',          # 留空＝墩高一半
        'break_v_on': False,      # 垂直截斷線：保留左側，截掉 break_v_m 右側
        'break_v_m': '',          # 距左緣（m），留空＝全寬一半
    }


def parse_pier_spec(text: str | dict | None) -> dict | None:
    if isinstance(text, dict):
        return dict(text) if text else None
    s = str(text or '').strip()
    if not s or not s.startswith('{'):
        return None
    try:
        obj = json.loads(s)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def format_pier_spec(spec: dict | None) -> str:
    if not spec:
        return ''
    return json.dumps(spec, ensure_ascii=False, separators=(',', ':'))


def resolve_pier_spec(
    sec: SectionModel,
    raw: str | dict | None,
    *,
    site_pier_type: str = '',
    clearance_m: float | None = None,
    has_anti_fall_hint: bool = False,
) -> dict:
    base = default_pier_spec(
        sec,
        site_pier_type=site_pier_type,
        clearance_m=clearance_m,
        has_anti_fall_hint=has_anti_fall_hint,
    )
    parsed = parse_pier_spec(raw)
    if parsed is None:
        return base
    out = dict(base)
    out.update(parsed)
    out['pier_type'] = normalize_pier_type(out.get('pier_type'))
    return out


def compute_pier_model(
    sec: SectionModel,
    raw_spec: str | dict | None = None,
    *,
    site_pier_type: str = '',
    clearance_m: float | None = None,
    has_anti_fall_hint: bool = False,
    span_count: int = 1,
    abut_seat_m: float | None = None,
) -> PierModel:
    """整合橫斷面與橋墩／防落設定，計算立面繪圖與 CAD 幾何模型。"""
    sc = max(1, int(span_count or 1))
    pier_cnt = max(0, sc - 1)
    full_w = sec.full_width if sec.full_width > 0 else (sec.allocated_width if sec.allocated_width > 0 else 8.5)
    spec = resolve_pier_spec(
        sec, raw_spec,
        site_pier_type=site_pier_type,
        clearance_m=clearance_m,
        has_anti_fall_hint=has_anti_fall_hint,
    )
    ptype = normalize_pier_type(spec.get('pier_type'))
    cap_w = max(1.0, to_float(spec.get('cap_width_m')) or full_w)
    raw_short = to_float(spec.get('cap_short_m'))
    cap_short_auto = not (raw_short and raw_short > 0)
    cap_short = round(2.0 * (abut_seat_m if (abut_seat_m and abut_seat_m > 0) else 0.60), 3) if cap_short_auto \
        else max(0.3, float(raw_short))
    cap_h = max(0.25, to_float(spec.get('cap_height_m')) or 0.80)
    cap_end_h = to_float(spec.get('cap_end_height_m'))
    if cap_end_h is None or cap_end_h <= 0:
        cap_end_h = cap_h * 0.65 if ptype == PIER_SINGLE_COL else cap_h
    cap_end_h = min(cap_h, max(0.25, cap_end_h))
    has_cap = bool(spec.get('has_cap_beam', True)) if ptype == PIER_WALL else True
    pier_h = max(0.8, to_float(spec.get('pier_height_m')) or 3.0)
    bearing_h = max(0.0, min(0.6, to_float(spec.get('bearing_height_m')) if spec.get('bearing_height_m') not in ('', None) else 0.15))

    col_w = max(0.25, to_float(spec.get('col_width_m')) or (1.2 if ptype == PIER_SINGLE_COL else 0.8))
    if ptype == PIER_SINGLE_COL:
        col_cnt = 1
    elif ptype == PIER_WALL:
        col_cnt = 1
        col_w = min(cap_w, max(0.5, col_w))
    elif ptype == PIER_PILE_BENT:
        col_cnt = max(2, min(12, int(round(to_float(spec.get('col_count')) or 4))))
    else:  # PIER_MULTI_COL
        col_cnt = max(2, min(8, int(round(to_float(spec.get('col_count')) or 2))))

    col_rows = 2 if (ptype in DOUBLE_ROW_TYPES and int(round(to_float(spec.get('col_rows')) or 1)) >= 2) else 1
    raw_row_sp = to_float(spec.get('row_spacing_m')) or 0.0
    row_sp = round(raw_row_sp if raw_row_sp > 0 else (max(1.5, col_w * 2.0) if col_rows >= 2 else 0.0), 3)
    col_sp = max(0.0, to_float(spec.get('col_spacing_m')) or 0.0)
    # 上（窄）／下（寬）帽梁：長邊相同；(單)柱式為斜肩帽梁，不適用
    cap_split = has_cap and ptype != PIER_SINGLE_COL and bool(spec.get('cap_split', False))
    low_h = max(0.25, to_float(spec.get('lower_cap_height_m')) or 0.80) if cap_split else 0.0
    low_short = (to_float(spec.get('lower_cap_short_m')) or 0.0) if cap_split else 0.0
    if cap_split and low_short <= 0:
        low_short = default_lower_cap_short_m(cap_short, col_rows, row_sp, col_w)
    has_footing = bool(spec.get('has_footing', ptype != PIER_PILE_BENT))
    has_tie_beam = bool(spec.get('has_tie_beam', False)) if ptype == PIER_PILE_BENT else False

    cap_x_left = (full_w - cap_w) / 2.0
    cap_cx = cap_x_left + cap_w / 2.0

    # ── 計算各墩柱／排樁／墩牆 X 位置 ──
    eff_spacing, shafts, warnings = _pier_shafts(cap_cx, cap_w, cap_x_left, col_cnt, col_sp, col_w, pier_h)

    if cap_split and low_short < cap_short - 1e-6:
        warnings.append(f'下帽梁短邊投影 {fmt_num(low_short, 2)} m 小於上帽梁 {fmt_num(cap_short, 2)} m，請確認')
    rows_w = row_sp + col_w
    if has_cap and col_rows >= 2 and rows_w > (low_short if cap_split else cap_short) + 1e-6:
        warnings.append(f'雙排外緣寬 {fmt_num(rows_w, 2)} m 超出{"下" if cap_split else ""}帽梁短邊投影 '
                        f'{fmt_num(low_short if cap_split else cap_short, 2)} m，請確認短邊投影或雙排縱距')

    # ── 支承墊（對齊橫斷面每支主梁）──
    bearings, girders = _pier_bearings(bearing_h, sec)

    # ── 防落設施（剪力榫／止震塊）──
    has_af = bool(spec.get('has_anti_fall', False)) and not sec.is_slab_like      # 板橋不設防落
    inner_l, lc_l, rc_l = (max(0.10, to_float(spec.get(f'{k}_af_length_m')) or AF_LENGTH_M)
                           for k in ('inner', 'left_cant', 'right_cant'))
    inner_af_on = bool(spec.get('inner_af_enabled', True))
    def_inner_w = default_inner_anti_fall_width(sec)
    raw_inner_w = to_float(spec.get('inner_af_width_m'))
    uses_def_w = raw_inner_w is None or raw_inner_w <= 0
    inner_w = def_inner_w if uses_def_w else raw_inner_w
    inner_h = max(0.15, to_float(spec.get('inner_af_height_m')) or 0.40)

    lc_on = bool(spec.get('left_cant_af_enabled', False))
    lc_w = max(0.10, to_float(spec.get('left_cant_af_width_m')) or 0.30)
    lc_h = max(0.15, to_float(spec.get('left_cant_af_height_m')) or 0.40)

    rc_on = bool(spec.get('right_cant_af_enabled', False))
    rc_w = max(0.10, to_float(spec.get('right_cant_af_width_m')) or 0.30)
    rc_h = max(0.15, to_float(spec.get('right_cant_af_height_m')) or 0.40)

    af_blocks = _pier_anti_fall_blocks(
        sec, girders, warnings, has_af=has_af, inner_af_on=inner_af_on, uses_def_w=uses_def_w, inner_w=inner_w,
        inner_h=inner_h, lc_on=lc_on, lc_w=lc_w, lc_h=lc_h, rc_on=rc_on, rc_w=rc_w, rc_h=rc_h,
        inner_l=inner_l, lc_l=lc_l, rc_l=rc_l, cap_lo=max(0.0, cap_x_left), cap_hi=min(full_w, cap_x_left + cap_w))
    for i, b in enumerate(sorted(af_blocks, key=lambda b: b.center_x), 1):
        b.no = i
    if af_blocks and max(b.length for b in af_blocks) > cap_short + 0.005:
        warnings.append(f'防落側面長 ({fmt_num(max(b.length for b in af_blocks), 2)}m) 大於帽梁短邊投影 ({fmt_num(cap_short, 2)}m)')

    # ── 截斷線 ──
    brk_h, brk_h_on, brk_v, brk_v_on = _pier_break_lines(full_w, pier_h, spec, warnings)

    span_tag = f'單跨橋（無中間橋墩，以下為下構／防落示意）' if pier_cnt == 0 else f'{sc} 跨橋（共 {pier_cnt} 座橋墩：P1～P{pier_cnt}）'
    row_tag = f'｜雙排{"樁" if ptype == PIER_PILE_BENT else "柱"}（2×{col_cnt} 支，縱距 {fmt_num(row_sp, 2)}m）' if col_rows >= 2 else ''
    af_tag = f'｜防落設施 {len(af_blocks)} 處' if has_af else '｜無防落設施'
    note = f'{ptype}{row_tag}｜{span_tag}{af_tag}'

    return PierModel(
        pier_type=ptype,
        span_count=sc,
        pier_count=pier_cnt,
        full_width_m=full_w,
        cap_x_left=cap_x_left,
        cap_width_m=cap_w,
        cap_short_m=cap_short,
        cap_short_auto=cap_short_auto,
        cap_height_m=round(cap_h + low_h, 3),
        cap_end_height_m=cap_end_h,
        cap_split=cap_split,
        lower_cap_short_m=round(low_short, 3),
        lower_cap_height_m=low_h,
        has_cap_beam=has_cap,
        pier_height_m=pier_h,
        bearing_height_m=bearing_h,
        col_count=col_cnt,
        col_rows=col_rows,
        row_spacing_m=row_sp,
        shaft_long_m=round(max(0.0, to_float(spec.get('shaft_long_m')) or 0.0), 3),
        col_width_m=col_w,
        col_spacing_m=round(eff_spacing, 3),
        has_footing=has_footing,
        has_tie_beam=has_tie_beam,
        shafts=shafts,
        bearings=bearings,
        has_anti_fall=has_af,
        inner_af_enabled=inner_af_on,
        default_inner_af_width_m=def_inner_w,
        inner_af_width_m=inner_w,
        inner_af_height_m=inner_h,
        left_cant_af_enabled=lc_on,
        left_cant_af_width_m=lc_w,
        left_cant_af_height_m=lc_h,
        right_cant_af_enabled=rc_on,
        right_cant_af_width_m=rc_w,
        right_cant_af_height_m=rc_h,
        anti_fall_blocks=af_blocks,
        break_h_on=brk_h_on,
        break_h_m=brk_h,
        break_v_on=brk_v_on,
        break_v_m=brk_v,
        warnings=warnings,
        note=note,
    )

def _pier_shafts(cap_cx, cap_w, cap_x_left, col_cnt, col_sp, col_w, pier_h):
    """計算各墩柱／排樁／墩牆 X 位置（單支置中；多支依柱距或帽梁寬自動均分），並檢核是否超出帽梁。"""
    shafts: list[PierShaft] = []
    warnings: list[str] = []
    if col_cnt == 1:
        shafts.append(PierShaft(
            index=1,
            x_left=cap_cx - col_w / 2.0,
            x_right=cap_cx + col_w / 2.0,
            center_x=cap_cx,
            width=col_w,
            height=pier_h,
        ))
        eff_spacing = 0.0
    else:
        if col_sp > 0:
            eff_spacing = col_sp
        else:
            # 依帽梁寬自動均分（兩端留合理邊距）
            edge_margin = max(col_w * 0.65, min(1.2, cap_w * 0.12))
            usable = max(col_w, cap_w - 2.0 * edge_margin - col_w)
            eff_spacing = usable / (col_cnt - 1) if col_cnt > 1 else 0.0
        span_total = eff_spacing * (col_cnt - 1)
        start_cx = cap_cx - span_total / 2.0
        for i in range(col_cnt):
            cx = start_cx + i * eff_spacing
            shafts.append(PierShaft(
                index=i + 1,
                x_left=cx - col_w / 2.0,
                x_right=cx + col_w / 2.0,
                center_x=cx,
                width=col_w,
                height=pier_h,
            ))
        if shafts[0].x_left < cap_x_left - 0.05 or shafts[-1].x_right > cap_x_left + cap_w + 0.05:
            warnings.append('墩柱／排樁總寬超出帽梁寬度，建議調小柱距或加大帽梁寬')
    return eff_spacing, shafts, warnings

def _pier_bearings(bearing_h, sec):
    """支承墊：對齊橫斷面每支主梁（預力 I 梁寬＝下翼板寬，其他梁型為梁寬 85%）。"""
    girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
    bearings: list[PierBearing] = []
    for g in girders:
        gw = max(0.20, float(g.get('width_m') or 0.35))
        bw_bot = girder_bottom_width_m(sec, g)
        bearings.append(PierBearing(
            girder_label=str(g.get('label') or ''),
            center_x=float(g['center_x_m']),
            # 預力 I 梁：支承寬預設＝下翼板寬；其他梁型維持梁寬 85%
            width=bw_bot if g.get('kind') == KIND_PCI else min(gw, max(0.20, gw * 0.85)),
            height=bearing_h,
        ))
    return bearings, girders

def _pier_anti_fall_blocks(sec, girders, warnings, *, has_af, inner_af_on, uses_def_w, inner_w, inner_h,
                           lc_on, lc_w, lc_h, rc_on, rc_w, rc_h, inner_l, lc_l, rc_l, cap_lo, cap_hi):
    """防落設施（剪力榫／止震塊）：梁間、左／右懸臂端（由外緣往主梁算）。"""
    af_blocks: list[AntiFallBlock] = []
    if has_af and girders:
        # 1. 梁間防落（預設寬度＝該格梁與梁間板寬，可手動覆寫）
        if inner_af_on:
            af_blocks.extend(_inner_anti_fall_blocks(sec, girders, warnings, uses_def_w, inner_w, inner_h, inner_l))
        # 2. 左懸臂端防落
        if lc_on:
            af_blocks.append(_cant_anti_fall_block(sec, girders[0], warnings, left=True, width=lc_w, height=lc_h, length=lc_l,
                                                   cap_lo=cap_lo, cap_hi=cap_hi))
        # 3. 右懸臂端防落
        if rc_on:
            af_blocks.append(_cant_anti_fall_block(sec, girders[-1], warnings, left=False, width=rc_w, height=rc_h, length=rc_l,
                                                   cap_lo=cap_lo, cap_hi=cap_hi))
    return af_blocks


def _inner_anti_fall_blocks(sec, girders, warnings, uses_def_w, inner_w, inner_h, inner_l) -> list[AntiFallBlock]:
    """梁間防落：同一段相鄰主梁之間，坐落帽梁頂面（預力 I 梁緊貼下翼板）。"""
    blocks: list[AntiFallBlock] = []
    for i in range(len(girders) - 1):
        gl, gr = girders[i], girders[i + 1]
        if gl.get('segment') != gr.get('segment'):
            continue
        gl_w = max(0.15, girder_bottom_width_m(sec, gl))     # 預力 I 梁：緊貼下翼板
        gr_w = max(0.15, girder_bottom_width_m(sec, gr))
        x_gap_l = float(gl['center_x_m']) + gl_w / 2.0
        x_gap_r = float(gr['center_x_m']) - gr_w / 2.0
        clear_gap = max(0.0, x_gap_r - x_gap_l)
        if clear_gap <= 0.05:
            continue
        # 若未覆寫，每格預設採用該格梁間板寬（等距時即 inner_slab_width）
        bw = clear_gap if uses_def_w else inner_w
        exceeds = bw > clear_gap + 0.01
        if exceeds:
            warnings.append(
                f'梁間防落寬 ({fmt_num(bw, 2)}m) 大於 {gl["label"]}–{gr["label"]} 淨距 ({fmt_num(clear_gap, 2)}m)'
            )
        draw_w = min(bw, clear_gap)
        cx = (x_gap_l + x_gap_r) / 2.0
        blocks.append(AntiFallBlock(
            position='inner',
            label=f'{gl["label"]}–{gr["label"]}',
            x_left=cx - draw_w / 2.0,
            x_right=cx + draw_w / 2.0,
            center_x=cx,
            width=bw,
            height=inner_h,
            length=inner_l,
            uses_default_slab_width=uses_def_w,
            clear_gap_m=round(clear_gap, 3),
            exceeds_gap=exceeds,
        ))
    return blocks


def _cant_anti_fall_block(sec, girder, warnings, *, left: bool, width, height, length, cap_lo, cap_hi) -> AntiFallBlock:
    """懸臂端防落：由橋面（帽梁）外緣往最外側主梁計算寬度，坐落帽梁頂面；寬度超過懸臂淨寬時畫到主梁為止。"""
    side = '左' if left else '右'
    half = max(0.15, girder_bottom_width_m(sec, girder)) / 2.0
    face = float(girder['center_x_m']) + (-half if left else half)
    edge = cap_lo if left else cap_hi
    room = round(max(0.0, face - edge if left else edge - face), 3)
    exceeds = width > room + 0.01
    if exceeds:
        warnings.append(f'{side}懸臂端防落寬 ({fmt_num(width, 2)}m) 大於外緣到主梁的淨距 ({fmt_num(room, 2)}m)')
    draw_w = min(width, room)
    xl, xr = (edge, edge + draw_w) if left else (edge - draw_w, edge)
    return AntiFallBlock(
        position='left_cant' if left else 'right_cant', label=f'{side}懸臂端',
        x_left=xl, x_right=xr, center_x=(xl + xr) / 2.0, width=width, height=height, length=length,
        clear_gap_m=room, exceeds_gap=exceeds,
    )


def _pier_break_lines(full_w, pier_h, spec, warnings):
    """水平／垂直截斷線位置（留空或超出範圍時改為墩高／全寬一半）。"""
    brk_h_on = bool(spec.get('break_h_on', False))
    brk_h = to_float(spec.get('break_h_m'))
    brk_h = round(pier_h / 2.0, 3) if (brk_h is None or brk_h <= 0) else brk_h
    if brk_h >= pier_h:
        if brk_h_on:
            warnings.append('水平截斷線超過墩高，已改為墩高一半')
        brk_h = round(pier_h / 2.0, 3)
    brk_v_on = bool(spec.get('break_v_on', False))
    brk_v = to_float(spec.get('break_v_m'))
    brk_v = round(full_w / 2.0, 3) if (brk_v is None or brk_v <= 0) else brk_v
    if brk_v >= full_w - 0.1:
        if brk_v_on:
            warnings.append('垂直截斷線超出橋寬，已改為全寬一半')
        brk_v = round(full_w / 2.0, 3)
    return brk_h, brk_h_on, brk_v, brk_v_on
