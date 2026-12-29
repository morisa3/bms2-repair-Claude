"""單次 DXF 匯出期間共用的狀態（原 cad_export 的模組全域變數；跨模組改寫須透過本模組屬性）。"""
from __future__ import annotations

from .constants import _DASH_LTSCALE

ACTIVE_LTSCALE: float = _DASH_LTSCALE
ANN_DRAWN: set[str] = set()  # 本次匯出已在圖面以引線標註的缺失 id（其餘列入說明區）
ANN_TEXT: set[str] = set()   # 本次匯出已寫出引線說明文字的缺失 id
CALLOUTS_OUT: list[dict] = []  # 本次匯出每一則引線說明的位置與換算基準（排版頁直接拖曳用；見 callouts.record_callout）
OWNERS: list[tuple[int, str | None, int]] = []  # 本次匯出各段圖元屬於哪個圖塊 (起始序號, 圖塊 id, 頁)，見 page_check.owner_at
IMAGES_OUT: list[tuple[int, str, int]] = []     # 本次匯出用到的圖片 (頁, 檔名, 位元組數)
PHOTOS_OUT: list[tuple[int, str, tuple[float, float, float, float]]] = []  # 本次匯出的圖片 (頁, 原檔路徑, 框)，供預覽貼圖
ACTIVE_BLOCK: str | None = None                  # 正在繪製的圖塊 id
ACTIVE_BREAKS: dict = {}                         # 正在繪製的圖塊的微調內容（引線說明斷句用；見 tweaks）
CALLOUT_HANDLES: set[str] = set()                # 本次匯出引線說明文字的圖元代號
CLEAN_NOTES: list[tuple] = []                    # 本次匯出的橋面清理說明 (圖塊 id, 圖元代號, 自動斷行的文字)；位移與斷句畫圖時已套用
TEXT_KEYS: dict[str, str] = {}                   # 本次匯出局部斷面圖文字的代號 {圖元代號: DetailDrawing.text_keys}
TITLES: dict[str, str] = {}                      # 本次匯出各圖塊實際寫出的圖名 {圖塊 id: 圖名}
DIMS: list = []                                  # 本次匯出畫的尺寸標註（primitives.Dim），排版頁移動尺寸線用
LEADER_TIP: str = 'arrow'                        # 引線在缺失端的樣式（整座橋的設定；個別標註可另設）
LINKED: set[str] = set()                         # 與其他圖面對齊投影的圖塊 id
TWEAK_PARTS: dict = {}                           # 有微調的圖塊 {id: (圖元, 原文字)}
ACTIVE_PAGE_BOUNDS: tuple[float, float, float, float] | None = None
ACTIVE_SEAL_BOX: tuple[float, float, float, float] | None = None
ACTIVE_ZOOM: float = 1.0                         # 正在繪製的圖塊的插入倍率（單塊比例）；圖塊內 1 單位＝圖紙 ACTIVE_ZOOM 單位
ACTIVE_SKIP_KEYS: set[str] = set()
ACTIVE_CENTERS_OUT: dict[str, list[tuple[float, float]]] | None = None
ACTIVE_TEXT_OUT: list[tuple[float, float, float, float]] | None = None  # 收集引線說明文字範圍 (x0, y0, x1, y1)，供計算圖塊外框
