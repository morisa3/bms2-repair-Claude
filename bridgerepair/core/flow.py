"""水流方向的換算：鏡像、旋轉與平面圖箭頭位置。"""
from __future__ import annotations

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
