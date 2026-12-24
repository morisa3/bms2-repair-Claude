"""單次 DXF 匯出期間共用的狀態（原 cad_export 的模組全域變數；跨模組改寫須透過本模組屬性）。"""
from __future__ import annotations

from .constants import _DASH_LTSCALE

ACTIVE_LTSCALE: float = _DASH_LTSCALE
ANN_DRAWN: set[str] = set()  # 本次匯出已在圖面以引線標註的缺失 id（其餘列入說明區）
ACTIVE_PAGE_BOUNDS: tuple[float, float, float, float] | None = None
ACTIVE_SEAL_BOX: tuple[float, float, float, float] | None = None
ACTIVE_SKIP_KEYS: set[str] = set()
ACTIVE_CENTERS_OUT: dict[str, list[tuple[float, float]]] | None = None
ACTIVE_TEXT_OUT: list[tuple[float, float, float, float]] | None = None  # 收集引線說明文字範圍 (x0, y0, x1, y1)，供計算圖塊外框
