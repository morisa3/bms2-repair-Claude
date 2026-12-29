"""橋台型式與側視（縱向剖面）幾何：重力式（半重力式視為重力式）、短塊式、懸臂式（零 Qt 依賴）。

座標（單位 m）：x＝0 在橋座（放置主梁處）靠跨徑側的外緣，往背填土方向為正；y＝0 為梁下地面。
- 橋座頂高＝梁下淨高 C；淨高分配＝外緣突出高（H2／HF4，若有）＋剩餘高度。
- 背牆（胸牆）在橋座後方：重力式寬 30cm、懸臂式寬 B4；背牆前緣＝主梁梁端＝頭尾橫隔梁外緣（切齊）。
- 背牆高 H1（重力式）／HF5（懸臂式）＝梁高（T 梁、I 梁，可選含／不含支承）或板厚（板橋，不含支承）；
  梁橋背牆頂再加橋面板厚，與橋面板頂齊平。
- 外緣突出（重力式 H2、懸臂式 HF4）：高度預設 40cm，突出距離重力式 10cm、懸臂式 5cm，可取消；
  橋座寬（重力式 B2、懸臂式 B2+B3）含突出距離。
- 地面以下基礎不全畫：剖面畫到水平截斷線（預設地面下 60cm，可改位置）以折斷線收尾；
  可另加垂直截斷線（距橋座前緣 x 處），省略背填土側的牆身。

重力式背面坡 0.3:1、前面坡 0.1:1（標準圖）；懸臂式牆身前坡約 1:0.05（SLP1）、背坡約 1:0.11（SLP2），
背牆下方有背側托座斜角（BM1／HB4 約 45cm）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace

from .pier import ANTI_FALL_KEYS, compute_pier_model, max_anti_fall_height, resolve_pier_spec, side_anti_fall
from .section import SectionModel

ABUT_GRAVITY = '重力式'
ABUT_STUB = '短塊式'
ABUT_CANTILEVER = '懸臂式'
ABUT_TYPES = (ABUT_GRAVITY, ABUT_STUB, ABUT_CANTILEVER)

# 橋座寬下拉選單（cm）
GRAVITY_SEAT_CHOICES = tuple(range(40, 101, 10))      # 重力式 B2：40～100，每 10cm
STUB_SEAT_CHOICES = tuple(range(40, 101, 10))         # 短塊式比照重力式
CANTILEVER_SEAT_CHOICES = tuple(range(40, 81, 5))     # 懸臂式 B2+B3：40～80，每 5cm

GRAVITY_BACKWALL_CM = 30
CANTILEVER_BACKWALL_CM = 35
LEDGE_H_CM = 40
LEDGE_PROJ_CM = {ABUT_GRAVITY: 10, ABUT_CANTILEVER: 5}
BEARING_CM = 15
BREAK_DEPTH_M = 0.6
GRAVITY_FRONT_BATTER = 0.1
GRAVITY_BACK_BATTER = 0.3
CANT_FRONT_BATTER = 0.05
CANT_BACK_BATTER = 0.11
CANT_STEM_TOP_M = 0.50
CANT_HAUNCH_H_M = 0.45


def normalize_abutment_type(raw) -> str:
    """基本資料的橋台型式 → 三種之一（半重力式＝重力式；半短塊式＝短塊式；扶壁式等牆式＝懸臂式）。"""
    s = str(raw or '').strip()
    if s in ABUT_TYPES:
        return s
    if '短塊' in s or 'stub' in s.lower():
        return ABUT_STUB
    if '懸臂' in s or '扶壁' in s or 'cantilever' in s.lower():
        return ABUT_CANTILEVER
    return ABUT_GRAVITY


def seat_choices(abut_type: str) -> tuple[int, ...]:
    t = normalize_abutment_type(abut_type)
    if t == ABUT_CANTILEVER:
        return CANTILEVER_SEAT_CHOICES
    return STUB_SEAT_CHOICES if t == ABUT_STUB else GRAVITY_SEAT_CHOICES


def _snap_choice(value, choices: tuple[int, ...]) -> int:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 60.0
    return min(choices, key=lambda c: (abs(c - v), c))


def _f(value, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v


def default_abutment_spec(sec: SectionModel | None = None, *, site_abut_type: str = '',
                          clearance_m: float | None = None, has_anti_fall_hint: bool = False) -> dict:
    t = normalize_abutment_type(site_abut_type)
    is_slab = sec is not None and sec.is_slab_like
    clr = clearance_m if (clearance_m and clearance_m > 0) else (1.0 if t == ABUT_STUB else 3.0)
    return {
        'abut_type': t,
        'seat_cm': 60,
        'backwall_cm': CANTILEVER_BACKWALL_CM if t == ABUT_CANTILEVER else GRAVITY_BACKWALL_CM,
        'ledge_on': t != ABUT_STUB,
        'ledge_h_cm': LEDGE_H_CM,
        'ledge_proj_cm': LEDGE_PROJ_CM.get(t, 10),
        'include_bearing': not is_slab,
        'bearing_cm': 0 if is_slab else BEARING_CM,
        'clearance_m': round(float(clr), 2),
        'has_anti_fall': bool(has_anti_fall_hint),
        'af_height_cm': '',                             # 橋台防落高（cm）；舊檔用，新設定改存各位置的寬高（ANTI_FALL_KEYS）
        'break_h_cm': int(round(BREAK_DEPTH_M * 100)),   # 水平截斷線：地面下深度（負值＝地面上）
        'break_v_on': False,                            # 垂直截斷線（省略背填土側）
        'break_v_cm': '',                               # 距橋座前緣（cm）；留空＝背牆後 50cm
        'dim_flip': False,                              # 立面圖側面尺寸左右翻轉（淨高鏈改放右側、背牆高改放左側）
    }


def parse_abutment_spec(text) -> dict | None:
    if isinstance(text, dict):
        return dict(text) if text else None
    s = str(text or '').strip()
    if not s.startswith('{'):
        return None
    try:
        obj = json.loads(s)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def format_abutment_spec(spec: dict | None) -> str:
    return json.dumps(spec, ensure_ascii=False, separators=(',', ':')) if spec else ''


def resolve_abutment_spec(sec: SectionModel | None, raw=None, *, site_abut_type: str = '',
                          clearance_m: float | None = None, has_anti_fall_hint: bool = False) -> dict:
    """預設值＋已存設定；換型式時橋座寬、背牆寬與突出距離改用該型式的合法值。"""
    parsed = parse_abutment_spec(raw) or {}
    t = normalize_abutment_type(parsed.get('abut_type') or site_abut_type)
    out = default_abutment_spec(sec, site_abut_type=t, clearance_m=clearance_m,
                                has_anti_fall_hint=has_anti_fall_hint)
    out.update(parsed)
    out['abut_type'] = t
    out['seat_cm'] = _snap_choice(out.get('seat_cm'), seat_choices(t))
    return out


@dataclass
class AbutmentModel:
    abut_type: str = ABUT_GRAVITY
    seat_w: float = 0.60              # 重力式 B2／懸臂式 B2+B3（含外緣突出距離）
    backwall_w: float = 0.30          # 重力式 30cm／懸臂式 B4
    ledge_on: bool = True
    ledge_h: float = 0.40             # 重力式 H2／懸臂式 HF4
    ledge_proj: float = 0.10          # 重力式 10cm／懸臂式 B1 5cm
    top_h: float = 0.90               # 重力式 H1／懸臂式 HF5（背牆高於橋座）
    girder_depth: float = 0.90        # 梁高或板厚
    deck_t: float = 0.0               # 梁橋的橋面板厚（板橋＝0，板厚即 girder_depth）
    bearing_h: float = 0.15           # 支承高（板橋 0）
    include_bearing: bool = True
    is_slab: bool = False
    clearance: float = 3.0            # 梁下淨高＝主梁底至地面（＝支承厚＋H2＋剩餘高度）
    has_anti_fall: bool = False
    af_height: float = 0.0            # 舊檔的橋台防落高（m）；0＝未另外指定
    af_spec: dict = field(default_factory=dict)   # 橋台自己的防落位置與寬高（ANTI_FALL_KEYS）；空＝沿用橋墩
    remaining_h: float = 2.45         # 淨高扣掉支承厚與外緣突出高的剩餘高度
    break_h: float = BREAK_DEPTH_M    # 水平截斷線在地面下的深度（m；負值＝地面上）
    break_v_on: bool = False          # 垂直截斷線
    break_v_x: float = 1.40           # 垂直截斷線距橋座前緣（m，往背填土方向）
    dim_flip: bool = False            # 立面圖側面尺寸左右翻轉（預設：淨高鏈在左、背牆高在右，皆放構件外側）
    warnings: list[str] = field(default_factory=list)

    # ── 主要高程（y） ──
    @property
    def seat_y(self) -> float:
        """橋座頂高＝梁下淨高扣掉支承厚（梁下淨高自主梁底起算）。"""
        return max(0.0, self.clearance - self.bearing_h)

    @property
    def seat_clear(self) -> float:
        """橋座頂至地面高度。"""
        return self.seat_y

    @property
    def girder_bottom_y(self) -> float:
        return self.seat_y + self.bearing_h

    @property
    def backwall_top_y(self) -> float:
        """背牆頂與橋面板頂齊平（H1／HF5 以上再加橋面板厚）。"""
        return self.superstructure_top_y

    @property
    def backwall_h(self) -> float:
        """背牆自橋座頂起算的總高＝H1（HF5）＋橋面板厚。"""
        return self.backwall_top_y - self.seat_y

    @property
    def superstructure_top_y(self) -> float:
        """梁頂＋橋面板頂（板橋為板頂）。"""
        return self.girder_bottom_y + self.girder_depth + self.deck_t

    @property
    def backwall_face_x(self) -> float:
        """背牆前緣＝主梁梁端＝頭尾橫隔梁外緣。"""
        return self.seat_w

    @property
    def seat_label(self) -> str:
        return 'B2+B3' if self.abut_type == ABUT_CANTILEVER else 'B2'

    @property
    def top_label(self) -> str:
        return 'HF5' if self.abut_type == ABUT_CANTILEVER else 'H1'

    @property
    def ledge_label(self) -> str:
        return 'HF4' if self.abut_type == ABUT_CANTILEVER else 'H2'

    @property
    def backwall_label(self) -> str:
        return 'B4' if self.abut_type == ABUT_CANTILEVER else '30'

    @property
    def break_y(self) -> float:
        """水平截斷線高程（y）。"""
        return -self.break_h

    def profile(self, bottom_y: float | None = None) -> list[tuple[float, float]]:
        """橋台剖面外框（逆時針），底邊在水平截斷線；有垂直截斷線時切掉 x＞break_v_x 的部分。"""
        pts = self._raw_profile(bottom_y)
        if self.break_v_on:
            pts = clip_polygon_x_max(pts, self.break_v_x)
        return pts

    def _raw_profile(self, bottom_y: float | None = None) -> list[tuple[float, float]]:
        yb = self.break_y if bottom_y is None else float(bottom_y)
        C, S, bw = self.seat_y, self.seat_w, self.backwall_w
        top = self.backwall_top_y
        lh = self.ledge_h if self.ledge_on else 0.0
        lp = self.ledge_proj if self.ledge_on else 0.0
        pts: list[tuple[float, float]] = [(0.0, C)]
        if self.abut_type == ABUT_STUB:
            pts += [(0.0, yb), (S + bw, yb), (S + bw, top), (S, top), (S, C)]
            return pts
        front_batter = CANT_FRONT_BATTER if self.abut_type == ABUT_CANTILEVER else GRAVITY_FRONT_BATTER
        stem_top = C - lh
        if lh > 0:
            pts += [(0.0, stem_top), (lp, stem_top)]
        front_bot_x = lp - front_batter * max(0.0, stem_top - yb)
        pts.append((front_bot_x, yb))
        if self.abut_type == ABUT_CANTILEVER:
            haunch_top = C - (lh if lh > 0 else 0.40)
            stem_back_top = lp + CANT_STEM_TOP_M
            if stem_back_top < S + bw - 1e-3:
                haunch_bot = haunch_top - CANT_HAUNCH_H_M
                back_bot_x = stem_back_top + CANT_BACK_BATTER * max(0.0, haunch_bot - yb)
                pts += [(back_bot_x, yb), (stem_back_top, haunch_bot), (S + bw, haunch_top)]
            else:
                back_bot_x = S + bw + CANT_BACK_BATTER * max(0.0, haunch_top - yb)
                pts += [(back_bot_x, yb), (S + bw, haunch_top)]
        else:
            back_bot_x = S + bw + GRAVITY_BACK_BATTER * max(0.0, top - yb)
            pts.append((back_bot_x, yb))
        pts += [(S + bw, top), (S, top), (S, C)]
        return pts

    def bearing_rect(self) -> tuple[float, float, float, float] | None:
        """支承 (x, y, w, h)：位於橋座中央偏梁端側。"""
        if self.bearing_h <= 0:
            return None
        lp = self.ledge_proj if self.ledge_on else 0.0
        w = max(0.15, min(0.35, (self.seat_w - lp) * 0.6))
        cx = lp + (self.seat_w - lp) * 0.55
        return (cx - w / 2.0, self.seat_y, w, self.bearing_h)

    def to_dict(self) -> dict:
        return {
            'abut_type': self.abut_type,
            'seat_w_m': round(self.seat_w, 3),
            'backwall_w_m': round(self.backwall_w, 3),
            'ledge_on': self.ledge_on,
            'ledge_h_m': round(self.ledge_h, 3),
            'ledge_proj_m': round(self.ledge_proj, 3),
            'top_h_m': round(self.top_h, 3),
            'backwall_h_m': round(self.backwall_h, 3),
            'bearing_h_m': round(self.bearing_h, 3),
            'include_bearing': self.include_bearing,
            'clearance_m': round(self.clearance, 3),
            'remaining_h_m': round(self.remaining_h, 3),
            'has_anti_fall': self.has_anti_fall,
            'af_height_m': round(self.af_height, 3),
            'anti_fall': dict(self.af_spec),        # 空＝沿用橋墩的防落位置
            'break_lines': {'horizontal_below_ground_m': round(self.break_h, 3),
                            'vertical_on': self.break_v_on, 'vertical_x_m': round(self.break_v_x, 3)},
            'labels': {'seat': self.seat_label, 'top': self.top_label, 'ledge': self.ledge_label,
                       'backwall': self.backwall_label},
        }


def abutment_view_break(abut: AbutmentModel, below_girder_m: float) -> AbutmentModel:
    """繪圖工作與出圖的折斷：橋台立面圖只畫主梁底以下 below_girder_m；0 或橋台沒有更深時不變。至少露出支承與橋座邊緣。"""
    depth = max(float(below_girder_m), abut.bearing_h + 0.2)
    if below_girder_m <= 0 or depth >= abut.clearance + abut.break_h - 1e-6:
        return abut
    return replace(abut, break_h=round(depth - abut.clearance, 6))


def compute_abutment_model(sec: SectionModel | None, raw=None, *, site_abut_type: str = '',
                           clearance_m: float | None = None, has_anti_fall_hint: bool = False) -> AbutmentModel:
    spec = resolve_abutment_spec(sec, raw, site_abut_type=site_abut_type, clearance_m=clearance_m,
                                 has_anti_fall_hint=has_anti_fall_hint)
    t = spec['abut_type']
    sec = sec or SectionModel()
    is_slab = sec.is_slab_like
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    if is_slab:
        depth, deck_extra = deck_t, 0.0
    else:
        depth = sec.max_girder_height if sec.max_girder_height > 0 else 0.90
        deck_extra = deck_t
    warnings: list[str] = []
    bearing = 0.0 if is_slab else max(0.0, _f(spec.get('bearing_cm'), BEARING_CM) / 100.0)
    include_bearing = (not is_slab) and bool(spec.get('include_bearing', True))
    if not include_bearing:
        bearing = 0.0                  # 不含支承：主梁直接坐落橋座（H1＝梁高）
    top_h = depth + bearing

    seat = spec['seat_cm'] / 100.0
    bw_default = CANTILEVER_BACKWALL_CM if t == ABUT_CANTILEVER else GRAVITY_BACKWALL_CM
    backwall = max(0.15, _f(spec.get('backwall_cm'), bw_default) / 100.0)
    ledge_on = bool(spec.get('ledge_on', True)) and t != ABUT_STUB
    ledge_h = max(0.0, _f(spec.get('ledge_h_cm'), LEDGE_H_CM) / 100.0)
    ledge_proj = max(0.0, _f(spec.get('ledge_proj_cm'), LEDGE_PROJ_CM.get(t, 10)) / 100.0)
    if ledge_on and ledge_proj >= seat:
        ledge_proj = round(seat / 2.0, 3)
        warnings.append('外緣突出距離不可大於橋座寬，已改為橋座寬的一半')
    # 梁下淨高自主梁底起算＝支承厚＋H2（外緣突出高）＋剩餘高度
    clr = max(0.3, _f(spec.get('clearance_m'), 3.0), bearing + 0.2)
    seat_clr = clr - bearing
    lh = ledge_h if ledge_on else 0.0
    if lh >= seat_clr:
        lh = max(0.0, seat_clr - 0.1)
        ledge_h = lh
        warnings.append('外緣突出高度超過梁下淨高（扣除支承），已縮小')
    # 截斷線：水平線不可高過外緣突出底（至少留 20cm 牆身）；垂直線不可切到背牆
    brk_h = _f(spec.get('break_h_cm'), BREAK_DEPTH_M * 100) / 100.0
    brk_h = max(-(seat_clr - lh - 0.2), min(5.0, brk_h))
    brk_v_on = bool(spec.get('break_v_on', False))
    min_vx = seat + backwall + 0.10
    raw_vx = spec.get('break_v_cm')
    brk_vx = (_f(raw_vx, 0) / 100.0) if raw_vx not in ('', None) else (seat + backwall + 0.50)
    if brk_v_on and brk_vx < min_vx:
        brk_vx = min_vx
        warnings.append('垂直截斷線不可切到背牆，已移到背牆後 10cm')
    raw_af = spec.get('af_height_cm')
    af_h = 0.0 if raw_af in ('', None) else max(0.0, _f(raw_af, 0) / 100.0)
    if 0 < af_h < 0.10:
        af_h = 0.10
        warnings.append('防落高至少 10cm')
    if 'inner_af_enabled' in spec and spec.get('has_anti_fall') and not is_slab:
        long = max((_f(spec.get(f'{p}_af_length_m'), 0.0) for p in ('inner', 'left_cant', 'right_cant') if spec.get(f'{p}_af_enabled')), default=0.0)
        if long > seat + 0.005:
            warnings.append(f'防落側面長 {long * 100:.0f}cm 大於橋座寬 {seat * 100:.0f}cm，圖面畫到背牆為止')
    return AbutmentModel(
        af_height=round(af_h, 3),
        af_spec={k: spec.get(k) for k in ANTI_FALL_KEYS} if 'inner_af_enabled' in spec else {},
        abut_type=t, seat_w=seat, backwall_w=backwall, ledge_on=ledge_on, ledge_h=ledge_h,
        ledge_proj=ledge_proj, top_h=top_h, girder_depth=depth, deck_t=deck_extra, bearing_h=bearing,
        include_bearing=include_bearing, is_slab=is_slab, clearance=clr,
        has_anti_fall=bool(spec.get('has_anti_fall', False)) and not is_slab,      # 板橋不設防落
        remaining_h=round(seat_clr - lh, 3), warnings=warnings,
        break_h=round(brk_h, 3), break_v_on=brk_v_on, break_v_x=round(brk_vx, 3),
        dim_flip=bool(spec.get('dim_flip', False)),
    )


def abutment_clearance_chain(a: AbutmentModel) -> list[tuple[float, float, str, bool]]:
    """梁下淨高分段（自主梁底往下）：[(y_hi, y_lo, 標籤, 次要色)]＝支承、H2（外緣突出高）、剩餘高度。"""
    def cm(v: float) -> str:
        return f'{v * 100:.1f}'.rstrip('0').rstrip('.')
    out: list[tuple[float, float, str, bool]] = []
    if a.bearing_h > 1e-3:
        out.append((a.girder_bottom_y, a.seat_y, f'支承 {cm(a.bearing_h)}', True))
    lh = a.ledge_h if (a.ledge_on and a.ledge_h > 1e-3) else 0.0
    if lh > 0:
        out.append((a.seat_y, a.seat_y - lh, f'{a.ledge_label}={cm(lh)}', False))
    out.append((a.seat_y - lh, 0.0, cm(a.remaining_h), True))
    return out


def profile_x_extent(abut: AbutmentModel, y_lo: float, y_hi: float) -> tuple[float, float]:
    """橋台剖面在高程 y_lo～y_hi 之間的最左、最右 x（局部座標），供側面尺寸線放在構件外側。"""
    pts = abut.profile()
    lo, hi = sorted((float(y_lo), float(y_hi)))
    xs = [x for x, y in pts if lo - 1e-9 <= y <= hi + 1e-9]
    n = len(pts)
    for i in range(n):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
        if abs(y2 - y1) < 1e-9:
            continue
        for yy in (lo, hi):
            if (y1 - yy) * (y2 - yy) <= 0:
                xs.append(x1 + (yy - y1) * (x2 - x1) / (y2 - y1))
    if not xs:
        return 0.0, abut.seat_w + abut.backwall_w
    return min(xs), max(xs)


def clip_polygon_y_min(pts: list[tuple[float, float]], y_min: float) -> list[tuple[float, float]]:
    """多邊形保留 y≧y_min 的部分（側視圖水平折斷線截掉地面下／下部）。"""
    rot = [(-y, x) for x, y in pts]
    return [(x2, -y2) for y2, x2 in clip_polygon_x_max(rot, -float(y_min))]


def clip_polygon_x_max(pts: list[tuple[float, float]], x_max: float) -> list[tuple[float, float]]:
    """多邊形保留 x≦x_max 的部分（Sutherland–Hodgman 單一半平面）。"""
    out: list[tuple[float, float]] = []
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        a_in, b_in = a[0] <= x_max + 1e-9, b[0] <= x_max + 1e-9
        if a_in:
            out.append(a)
        if a_in != b_in and abs(b[0] - a[0]) > 1e-12:
            t = (x_max - a[0]) / (b[0] - a[0])
            out.append((x_max, a[1] + t * (b[1] - a[1])))
    return out


def effective_abutment_af_spec(abut: AbutmentModel, pier_spec: dict) -> dict:
    """橋台防落的位置與寬高：橋台有自己的設定就用；沒有（舊檔）則沿用橋墩設定，另指定過防落高者套用該高度。"""
    if abut.af_spec:
        return dict(abut.af_spec)
    out = {k: pier_spec.get(k) for k in ANTI_FALL_KEYS}
    if abut.af_height > 0:
        for k in ('inner_af_height_m', 'left_cant_af_height_m', 'right_cant_af_height_m'):
            out[k] = abut.af_height
    return out


def abutment_side_af_rect(abut: AbutmentModel, blocks, diaphragm_h_m: float, face: str = '') -> tuple[float, float, float, float, bool] | None:
    """側視圖防落 (x, y, 側面長, 高, 是否虛線)：自橋座（B2）外緣往背牆計算；diaphragm_h_m＜0＝無端橫隔梁、0＝與梁同高。"""
    af = side_anti_fall(blocks, face) if abut.has_anti_fall else None
    if af is None:
        return None
    length, height, hidden = af
    d_used = (diaphragm_h_m if diaphragm_h_m > 0 else abut.girder_depth) if diaphragm_h_m >= 0 else 0.0
    return 0.0, abut.seat_y, min(length, abut.seat_w), min(height, max_anti_fall_height(abut.girder_depth, abut.bearing_h, d_used)), hidden


def abutment_anti_fall(sec: SectionModel, abut: AbutmentModel | None, pier_raw, *,
                       clearance_m: float | None = None, span_count: int = 1) -> tuple[list, float]:
    """橋台防落塊（x 由 A1 往 A2 看、自橋面左緣起算）與側視圖的防落高（m；0＝不畫）。橋墩沒設防落也照樣計算。"""
    if abut is None or not abut.has_anti_fall:
        return [], 0.0
    spec = resolve_pier_spec(sec, pier_raw, clearance_m=clearance_m)
    spec.update(effective_abutment_af_spec(abut, spec))
    spec['has_anti_fall'] = True
    spec['bearing_height_m'] = abut.bearing_h
    if abut.af_spec:
        spec['cap_width_m'] = ''                # 橋座寬＝橋面全寬，與橋墩帽梁無關
    blocks = compute_pier_model(sec, spec, clearance_m=clearance_m, span_count=span_count).anti_fall_blocks
    return blocks, max((b.height for b in blocks), default=0.0)


def default_pier_cap_short_m(abut: AbutmentModel | None) -> float:
    """帽梁短邊投影長預設＝橋台 B2（或 B2+B3）的 2 倍。"""
    seat = abut.seat_w if abut is not None else 0.60
    return round(2.0 * seat, 3)


def plan_support_kwargs(abut: AbutmentModel | None, pier_cap_short_m: float | None = None) -> dict:
    """compute_deck_plan_model 的支承參數：背牆寬、橋座寬、帽梁短邊投影長。"""
    if abut is None:
        return {}
    short = pier_cap_short_m if (pier_cap_short_m and pier_cap_short_m > 0) else default_pier_cap_short_m(abut)
    return {'abut_backwall_m': abut.backwall_w, 'abut_seat_m': abut.seat_w, 'pier_cap_short_m': short}
