"""DXF 匯出共用常數：輸出檔名、圖層、標準圖框位置、比例與照片分類關鍵字。"""
from __future__ import annotations




from ..sheet_layout import (
    DEFAULT_GENERAL_NOTE,
)



EXPORT_SUBDIR = 'cad_export'
IMAGE_SUBDIR = 'images'
TEMPLATE_SCR_NAME = '載入本橋到範本.scr'
LEGACY_ATTACH_SCR_NAME = '貼上位置圖與照片.scr'   # v1.13 以前的貼圖腳本（照片已內嵌 DXF，匯出時移除）
TEXT_STYLE = '標楷體'
FRAME_LAYER = 'BMS-圖框'
PHOTO_LAYER = 'BMS-照片'
NORTH_LAYER = 'BMS-指北針'

# 乾淨圖框.dwg 實測：每座橋一欄（S-1、S-2…），欄距 88.7；同一欄往下為 S-1a、S-1b…（列距 60.4）。
# 本程式 DXF 第 1 頁左下角 (0,0) 對應 S-1 圖框外框左下角 = 圖框圖塊插入點 (0, 60.4) 再偏移 (-0.6026, -0.473)。
FRAME_COL_STEP = 88.7
FRAME_S1_ORIGIN = (-0.6026, 59.927)
# 標題欄文字位置（相對本程式頁面左下角，1:100）：橋名＋修復示意圖、圖號
TITLE_POS = (29.96, 1.41, 0.55)
SHEET_NO_POS = (75.09, 2.55, 0.45)
_CN_NUM = '一二三四五六七八九十'
VALID_SCALES = (50, 100, 200)

_STANDARD_GENERAL_NOTE = DEFAULT_GENERAL_NOTE   # 向後相容


STRUCT_LAYER = '4'        # 基本圖面結構線條圖層（ACI 4 青藍色，對應 ZWCAD 圖層 4）
_DASH_LTSCALE = 0.02      # 1:100 虛線線型比例（0.02 方可於 ZWCAD 清晰顯示虛線）


_BASIC_PHOTO_KW = ('橋頭', '橋尾', '橋梁現況', '現況', '全景', '外觀', '名牌', '牌誌', '側照', '遠景', '近照', '引道')
_DEFECT_PHOTO_KW = (
    '剝落', '鋼筋', '裂縫', '龜裂', '植生', '植物', '積土', '伸縮縫', '排水孔', '洩水孔', '清理',
    '護欄', '欄杆', '損傷', '變形', '斷裂', '阻塞', '鏽蝕', '銹蝕', '破損', '滲水', '修補',
    '橋面板', '橫隔梁', '隔梁', '主梁', '橋墩', '橋台', '帽梁', '支承', '防落',
)
