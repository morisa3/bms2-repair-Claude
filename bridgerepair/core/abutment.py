"""橋台型式與立面（縱向剖面）幾何：重力式（半重力式視為重力式）、短塊式、懸臂式（零 Qt 依賴）。

座標（單位 m）：x＝0 在橋座（放置主梁處）靠跨徑側的外緣，往背填土方向為正；y＝0 為梁下地面。
- 橋座頂高＝梁下淨高 C；淨高分配＝外緣突出高（H2／HF4，若有）＋剩餘高度。
- 背牆（胸牆）在橋座後方：重力式寬 30cm、懸臂式寬 B4；背牆前緣＝主梁梁端＝頭尾橫隔梁外緣（切齊）。
- 背牆高 H1（重力式）／HF5（懸臂式）＝梁高（T 梁、I 梁，可選含／不含支承）或板厚（板橋，不含支承）；
  梁橋背牆頂再加橋面板厚，與橋面板頂齊平。
- 外緣突出（重力式 H2、懸臂式 HF4）：高度預設 40cm，突出距離重力式 10cm、懸臂式 5cm，可取消；
  橋座寬（重力式 B2、懸臂式 B2+B3）含突出距離。
- 地面以下基礎不全畫：剖面畫到地面下 break_depth 處以折斷線收尾。

重力式背面坡 0.3:1、前面坡 0.1:1（標準圖）；懸臂式牆身前坡約 1:0.05（SLP1）、背坡約 1:0.11（SLP2），
背牆下方有背側托座斜角（BM1／HB4 約 45cm）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .section import KIND_SOLID_SLAB, SectionModel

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
    is_slab = sec is not None and sec.kind == KIND_SOLID_SLAB and not sec.is_widened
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
    clearance: float = 3.0            # 梁下淨高＝橋座頂高
    has_anti_fall: bool = False
    remaining_h: float = 2.6          # 淨高扣掉外緣突出高的剩餘高度
    warnings: list[str] = field(default_factory=list)

    # ── 主要高程（y） ──
    @property
    def seat_y(self) -> float:
        return self.clearance

    @property
    def girder_bottom_y(self) -> float:
        return self.clearance + self.bearing_h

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

    def profile(self, bottom_y: float | None = None) -> list[tuple[float, float]]:
        """橋台剖面外框（逆時針，自橋座前緣頂點起），底邊在 bottom_y（預設地面下 0.6m，畫折斷線）。"""
        yb = -BREAK_DEPTH_M if bottom_y is None else float(bottom_y)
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
            'labels': {'seat': self.seat_label, 'top': self.top_label, 'ledge': self.ledge_label,
                       'backwall': self.backwall_label},
        }


def compute_abutment_model(sec: SectionModel | None, raw=None, *, site_abut_type: str = '',
                           clearance_m: float | None = None, has_anti_fall_hint: bool = False) -> AbutmentModel:
    spec = resolve_abutment_spec(sec, raw, site_abut_type=site_abut_type, clearance_m=clearance_m,
                                 has_anti_fall_hint=has_anti_fall_hint)
    t = spec['abut_type']
    sec = sec or SectionModel()
    is_slab = sec.kind == KIND_SOLID_SLAB and not sec.is_widened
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
    clr = max(0.3, _f(spec.get('clearance_m'), 3.0))
    lh = ledge_h if ledge_on else 0.0
    if lh >= clr:
        lh = max(0.0, clr - 0.1)
        ledge_h = lh
        warnings.append('外緣突出高度超過梁下淨高，已縮小')
    return AbutmentModel(
        abut_type=t, seat_w=seat, backwall_w=backwall, ledge_on=ledge_on, ledge_h=ledge_h,
        ledge_proj=ledge_proj, top_h=top_h, girder_depth=depth, deck_t=deck_extra, bearing_h=bearing,
        include_bearing=include_bearing, is_slab=is_slab, clearance=clr,
        has_anti_fall=bool(spec.get('has_anti_fall', False)),
        remaining_h=round(clr - lh, 3), warnings=warnings,
    )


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
