"""ZWCAD 標準版（Std／Pro 通用）DXF 圖塊與 SCR 腳本匯出引擎（不依賴 Qt）。

依貴公司標準圖檔 S-1~S-6(斗六).dxf 規範設計：
- 模型空間座標單位：公尺 (m)；斷面／平面尺寸標註文字顯示公分 (cm)，定位座標 (X/Y, xL/xR, Z) 顯示公尺 (m)。
- 圖層對照：
  - '0'    (白 7) : 位置圖標題 (橋梁位置圖 / N.T.S.)、指北針
  - '1'    (紅 1) : 鋼筋外露修補區 ANSI31 斜線填充、細線
  - '2'    (黃 2) : 橋梁主要結構線條、維修編號說明文字 (MTEXT, 字高 0.45 @ 1:100)
  - '3'    (綠 3) : 鋼構／防落設施／主梁強調線
  - '4'    (青 4) : 輔助線、擴建分離縫 (DASHED)、橋墩參考
  - 'TEXT' (紅 1) : 劣化照片標題 (%%U..., 字高 0.60 @ 1:100) 與通則說明 (字高 0.55 @ 1:100)
  - 'DIM'  (紅 1) : 工程尺寸標註線與定位座標標註
- 匯出內容（01.brigdeFEdata\\cad_export\\；有設定維修資料夾時為 {維修資料夾}\\cad_export\\）：
  1. {橋名}_工程圖.dxf       ：完整 1:1 向量工程圖（位置圖框＋指北針＋照片格陣＋橫斷面＋平面圖＋橋墩圖＋鋼筋外露標註＋標準說明）
     位置圖與照片直接以 IMAGE 物件放在 DXF 內（照片框內等比置中，與照片 dpi 無關），開檔即完整。
  2. images 資料夾           ：出圖用照片副本（EXIF 轉正、移除 dpi、長邊 1600px；DXF 以相對路徑 images\\… 參照，
                               插入範本時 .scr 再改寫為實際位置）
  3. 載入本橋到範本.scr      ：在標準圖框 dwg 中拖進視窗，自動刪除本橋舊圖塊、插入新版到 S-n 欄位並凍結重複圖框
  4. ZWCAD使用說明.txt       ：簡明操作步驟
- 文字樣式一律用「標楷體」(kaiu.ttf)，模型單位宣告為公分 ($INSUNITS=5)，與 乾淨圖框.dwg 一致，插入時不會被換算縮放。

本模組為相容入口：實作已拆分至 bridgerepair.core.cad 套件（constants／primitives／callouts／views／sheet／package）。
"""
from __future__ import annotations

from .cad.constants import (  # noqa: F401
    EXPORT_SUBDIR,
    FRAME_COL_STEP,
    FRAME_LAYER,
    FRAME_S1_ORIGIN,
    IMAGE_SUBDIR,
    LEGACY_ATTACH_SCR_NAME,
    NORTH_LAYER,
    PHOTO_LAYER,
    SHEET_NO_POS,
    STRUCT_LAYER,
    TEMPLATE_SCR_NAME,
    TEXT_STYLE,
    TITLE_POS,
    VALID_SCALES,
    _BASIC_PHOTO_KW,
    _CN_NUM,
    _DASH_LTSCALE,
    _DEFECT_PHOTO_KW,
)
from .cad.primitives import (  # noqa: F401
    _add_mtext,
    _add_text,
    _clip_seg_x,
    _cm,
    _draw_drawing_title,
    _draw_flow_arrow_dxf,
    _draw_hdim,
    _draw_north_arrow,
    _draw_sheet_frames,
    _draw_vdim,
    _fmt_m,
    _hbreak,
    _layer_explicit_color,
    _leader_dot,
    _lisp_str,
    _mtext_underline,
    _rect,
    _rect_cut,
    _setup_doc,
    _vbreak,
    _wc_escape,
    _wrap_cjk_text,
    cad_block_base,
    default_sheet_no,
    frame_insert_point,
    frame_slot,
    frame_slot_text,
)
from .cad.callouts import _draw_annotations_in_view, _draw_callout_groups, CALLOUT_W_M  # noqa: F401
from .cad.callout_text import _ann_key, format_group_callout, format_rebar_callout_mtext, group_quantity_formula  # noqa: F401
from .cad.view_section import (  # noqa: F401
    _draw_abutment_section_dxf, _draw_cross_section, _draw_one_girder_dxf, _draw_section_detail, _pci_points_m,
    detail_section_height, section_detail_cut_x,
)
from .cad.view_plan import _draw_deck_plan, _draw_deck_plan_upper  # noqa: F401
from .cad.view_supports import _draw_pier_elevation  # noqa: F401
from .cad.view_side import _draw_side_elevation  # noqa: F401
from .cad.sheet import (  # noqa: F401
    _build_dxf_document,
    _embed_image,
    build_preview_dxf_doc,
    format_cad_photo_caption,
)
from .cad.page_check import page_filter, page_photos  # noqa: F401
from .cad.tweaks import GRAPHIC, can_tweak, hidden_dims, page_elements  # noqa: F401
from .cad.package import (  # noqa: F401
    ExportResult,
    PageCheck,
    _image_fix_lisp,
    _mtext_box_model,
    _write_scr_text,
    audit_dxf_page_overflows,
    check_pages,
    drawn_titles,
    page_callouts,
    export_zwcad_package,
)
from .sheet_layout import CALLOUT_TEXT_H  # noqa: F401  （舊版可由 cad_export 取得，測試沿用）
