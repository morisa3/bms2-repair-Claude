"""拖曳時的對齊輔助線：與其他圖塊的邊緣、中心，或圖框中心對齊（零 Qt 依賴）。"""
from __future__ import annotations

Rect = tuple[float, float, float, float]        # (x0, y0, x1, y1)
Guide = tuple[float, float, float, float]       # 要畫的線段


def _axis(lo: float, hi: float, others: list[tuple[float, float]], tol: float, *, edges_only: bool, center: float | None):
    """單一軸向：(位移, 對齊的座標)；沒有夠近的為 (0, None)。"""
    cands = []
    for a, b in others:
        if edges_only:                      # 文字只對齊左緣（或頂緣）
            cands.append((a - lo, a))
            continue
        cands += [(t - s, t) for s in (lo, hi) for t in (a, b)]
        cands.append(((a + b) / 2 - (lo + hi) / 2, (a + b) / 2))
    if center is not None:
        cands.append((center - (lo + hi) / 2, center))
    best = min(cands, key=lambda c: abs(c[0]), default=None)
    return best if best is not None and abs(best[0]) <= tol else (0.0, None)


def snap(rect: Rect, others: list[Rect], tol: float, *, frame: Rect | None = None, text: bool = False) -> tuple[float | None, float | None, list[Guide]]:
    """回傳 (dx, dy, 輔助線)；dx、dy 為 None 表示該方向沒有可對齊的對象。text＝引線文字，只對齊左緣與頂緣。"""
    x0, y0, x1, y1 = rect
    fx, fy = ((frame[0] + frame[2]) / 2, (frame[1] + frame[3]) / 2) if frame else (None, None)
    dx, at_x = _axis(x0, x1, [(o[0], o[2]) for o in others], tol, edges_only=text, center=fx)
    if text:
        dy, at_y = _axis(-y1, -y0, [(-o[3], -o[1]) for o in others], tol, edges_only=True, center=None)
        dy, at_y = -dy, None if at_y is None else -at_y
    else:
        dy, at_y = _axis(y0, y1, [(o[1], o[3]) for o in others], tol, edges_only=False, center=fy)
    moved = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)

    def touches(o: Rect, i: int, at: float) -> bool:
        return any(abs(v - at) < 1e-6 for v in (o[i], o[i + 2], (o[i] + o[i + 2]) / 2))

    guides: list[Guide] = []
    if at_x is not None:
        hit = [moved, *(o for o in others if touches(o, 0, at_x))] if at_x != fx else [moved, frame]
        guides.append((at_x, min(o[1] for o in hit), at_x, max(o[3] for o in hit)))
    if at_y is not None:
        hit = [moved, *(o for o in others if touches(o, 1, at_y))] if at_y != fy else [moved, frame]
        guides.append((min(o[0] for o in hit), at_y, max(o[2] for o in hit), at_y))
    return (dx if at_x is not None else None), (dy if at_y is not None else None), guides
