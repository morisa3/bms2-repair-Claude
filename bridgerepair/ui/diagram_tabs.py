"""製圖區分頁編號。"""
from __future__ import annotations

TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE, TAB_SECTION, TAB_PIER, TAB_ABUT, TAB_LAYOUT, TAB_COVER, TAB_STD = range(9)
_NO_ANN_TABS = (TAB_ABUT, TAB_LAYOUT, TAB_COVER, TAB_STD)       # 不在圖上標註缺失的分頁
INNER_MODE = {'right': 'in_left', 'left': 'in_right'}      # 圖面方向 → 選單：看左護欄內側時，方向與右側視圖相同
