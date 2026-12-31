"""出圖排版預覽與多頁圖框模型（鎖定 乾淨圖框.dxf / S-1~S-6(斗六).dxf 實測圖框 79.4×55.4 @ 1:100；零 Qt 依賴）。

實測基準（來自 乾淨圖框.dxf Paper Space S-1 視埠與模型空間紅框）：
- 1:100 單頁模型空間有效圖框：79.4 × 55.4（底部標題欄 5.5，多頁垂直間距 60.4）
- 位置圖紅框：21.17 × 15.88（左上角）
- 單張照片紅框：15.00 × 11.25（3 欄排列，水平間距 1.00，垂直列距 13.37；幾張照片就產生幾個獨立可拖曳框）
- 支援平面圖分成「上構（路面＋橋護欄）」與「下構（主梁＋隔梁）」、左側視圖／右側視圖、平面圖 0°/90°/180°/270° 旋轉、
  以及每個圖面獨立勾選是否插入出圖。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .annotations import ABUT_GROUPS, PLAN_PARTS, RAIL_INNER, VIEW_PLAN, is_girder_group, is_plan_page_group, plan_group_parts, plan_part_pairs, side_note_on_plan, side_out_group
from .folders import BASIC, atomic_write_json
from .leader_layout import TIP_ARROW, load_leader_tip
from .note_modules import resolve
from .qty_table import load_edits

SHEET_LAYOUT_FILE = 'sheet_layout.json'

# 乾淨圖框.dxf / S-1~S-6(斗六).dxf 實測尺寸（1:100 基準，單位 m；1:100 時 1 CAD unit = 1m = 圖面 1cm）
BASE_SHEET_W_M = 79.4
BASE_SHEET_H_M = 55.4
BASE_TITLE_BAR_H_M = 5.5
BASE_PAGE_STEP_Y_M = 60.4
BASE_LOC_W_M = 21.17
BASE_LOC_H_M = 15.88
BASE_PHOTO_W_M = 15.00
BASE_PHOTO_H_M = 11.25
BASE_PHOTO_GAP_X_M = 1.00
BASE_PHOTO_CAP_H_M = 1.65
BASE_PHOTO_PITCH_Y_M = 13.37
VALID_SCALES = (50, 100, 200)
VALID_ROTATIONS = (0, 90, 180, 270)

# 標準圖框 0.dwg 黃色內框（可繪圖範圍，相對頁面左下角，1:100）：由實際插入截圖以紅框座標校準量測
BASE_DRAW_X0 = 0.60
BASE_DRAW_Y0 = 3.97
BASE_DRAW_X1 = 78.60
BASE_DRAW_Y1 = 54.85
# 0.dxf 右下角「技師執業圖記」自動避讓區（相對頁面左下角，1:100）
BASE_SEAL_X0 = 71.80
BASE_SEAL_Y0 = 3.97
BASE_SEAL_X1 = 78.60
BASE_SEAL_Y1 = 9.20

DEFAULT_GENERAL_NOTE = (
    '說明:\n'
    '  1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。\n'
    '  2.除另有註明外，平面及斷面尺寸單位為cm，高程及里程為m。'
)
NOTE_TEXT_H = 0.55          # 通則說明字高（1:100）
CALLOUT_TEXT_H = 0.45       # 鋼筋外露明細字高（1:100）
KAIU_EM = 1.40              # 標楷體全形字寬／字高（ZWCAD 實測；半形為一半）
MTEXT_LINE_FACTOR = 1.67    # MTEXT 預設行距約為字高 1.67 倍
NOTES_MIN_W = 12.0

BLOCK_LOCATION = 'location'
BLOCK_PHOTO = 'photo'
BLOCK_PHOTOS = 'photos'           # 舊版單一照片群組（載入舊 json 向後相容）
BLOCK_SECTION = 'section'
BLOCK_PLAN_UPPER = 'plan_upper'   # 橋面平面圖（上構：路面＋護欄）
BLOCK_PLAN_LOWER = 'plan_lower'   # 橋面板平面圖（下構：主梁＋橫隔梁）
BLOCK_PLAN_UPPER_ALL = 'plan_upper_all'  # 多跨全橋上構平面圖（S1～Sn 串接）
BLOCK_PLAN_LOWER_ALL = 'plan_lower_all'  # 多跨全橋下構平面圖（S1～Sn 串接）
BLOCK_PLAN = BLOCK_PLAN_LOWER     # 向後相容別名
BLOCK_PIER = 'pier'               # 橋墩立面圖正面
BLOCK_PIER_BACK = 'pier_back'     # 橋墩立面圖背面
BLOCK_PIER_LEFT = 'pier_left'     # 橋墩側視圖（由橋左側看）
BLOCK_PIER_RIGHT = 'pier_right'   # 橋墩側視圖（由橋右側看）
PIER_SIDE_KINDS = (BLOCK_PIER_LEFT, BLOCK_PIER_RIGHT)
PIER_KINDS = (BLOCK_PIER, BLOCK_PIER_BACK) + PIER_SIDE_KINDS
BLOCK_SIDE_LEFT = 'side_left'     # 左側視圖（上／下構）
BLOCK_SIDE_RIGHT = 'side_right'   # 右側視圖（上／下構）
BLOCK_NOTES = 'notes'
BLOCK_SECTION_ABUT = 'section_abut'   # 橋台端橫斷面（含橋台；ref 1＝A1、2＝A2）
BLOCK_ABUT_ELEV = 'abut_elev'       # 橋台立面圖（縱向剖面；ref 1＝A1、2＝A2）
BLOCK_SECTION_DETAIL = 'section_detail'   # 主梁、橋面板修復示意圖（橫斷面局部：護欄＋懸臂＋第一根主梁，右側截斷）
BLOCK_LOCAL_DETAIL = 'local_detail'       # 局部彎折斷面圖（ref 1~6：中隔梁／護欄／橋面板懸臂端／主梁／端隔梁／主梁＋橋面板）
BLOCK_QTY_TABLE = 'qty_table'             # 維修數量統計表圖
QTY_TABLE_W = 17.0                        # 統計表圖塊寬度（m @1:100）
LOCAL_DETAIL_SPECS: tuple[tuple[int, str, str], ...] = (
    # ref 沿用舊檔區塊 id（1＝原「橫隔梁」→中隔梁），順序＝畫面與清單排列
    (4, 'detail_girder_sides', '主梁橫斷面修補示意圖'),
    (5, 'detail_diaphragm_end', '端隔梁縱斷面修補示意圖'),
    (1, 'detail_diaphragm', '中隔梁縱斷面修補示意圖'),
    (3, 'detail_slab_sides', '橋面板懸臂端橫斷面修補示意圖'),
    (6, 'detail_girder_slab', '主梁及橋面板橫斷面修補示意圖'),
    (2, 'detail_nj_typeb', '護欄橫斷面修補示意圖'),
)
LOCAL_DETAIL_BY_REF = {r: (k, lbl) for r, k, lbl in LOCAL_DETAIL_SPECS}
LOCAL_DETAIL_BY_KEY = {k: (r, lbl) for r, k, lbl in LOCAL_DETAIL_SPECS}
_OLD_POSITIONS = {'outer': 'front', 'l_outer': 'front', 'inner': 'back'}   # v4.50 以前的修補位置代碼
DETAIL_MAG = 2.0                 # 修復示意圖放大倍率（1:100 圖面上以 1:50 繪製）
DEFAULT_DETAIL_H_CM = 25         # 主梁側面修補高度 H（平均）
DEFAULT_DETAIL_SLAB_H_CM = 15    # 橋面板側面修補高度 h（平均）
DEFAULT_SIDE_BREAK_M = 1.2       # 側視圖水平折斷線預設：主梁底以下 1.2m


def normalize_side_break_m(value) -> float:
    """側視圖折斷深度（m）：0＝不截斷；其餘限制 0.3～20m。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return DEFAULT_SIDE_BREAK_M
    if v <= 0:
        return 0.0
    return round(max(0.3, min(20.0, v)), 3)

FULL_LOWER_DIM_M = 1.2     # 全橋下構平面圖多一層總長尺寸，外框多留的寬度（1:100）
ROTATABLE_KINDS = (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL)

CALLOUT_RESERVE_W_M = 13.0   # 圖面有缺失引線說明時，右側預留的文字寬度（1:100）
_VIEW_TO_BLOCK = {
    'section': BLOCK_SECTION, 'plan': BLOCK_PLAN_LOWER, 'plan_upper': BLOCK_PLAN_UPPER, 'pier': BLOCK_PIER,
    'pier_back': BLOCK_PIER_BACK, 'pier_left': BLOCK_PIER_LEFT, 'pier_right': BLOCK_PIER_RIGHT,
    'side_left': BLOCK_SIDE_LEFT, 'side_right': BLOCK_SIDE_RIGHT,
}


def callout_block_kinds(annotations) -> tuple[str, ...]:
    """有右側引線說明的圖面種類（橋面清理／雙引線置中置於橋面中央，不佔右側說明寬度）。"""
    kinds: set[str] = set()
    for a in (annotations or []):
        if str(getattr(a, 'repair_type', '') or '') == '橋面清理' or str(getattr(a, 'leader_side', '') or '') == 'center':
            continue
        if side_note_on_plan(a):                 # 主梁側面缺失的說明寫在下構平面圖
            continue
        bk = _VIEW_TO_BLOCK.get(getattr(a, 'view', ''))
        if bk == BLOCK_SECTION and str(getattr(a, 'output_group', '') or '') in ('A1', 'A2'):
            bk = BLOCK_SECTION_ABUT          # 橫斷面 A1／A2 標註畫在橋台端橫斷面
        if bk:
            kinds.add(bk)
    return tuple(sorted(kinds))


def page_code(page_index: int, sheet_no: int = 1) -> str:
    """0 → 'S-1'，1 → 'S-1a'，2 → 'S-1b'…（sheet_no 為圖框欄位：S-2、S-2a…）"""
    n = max(1, int(sheet_no or 1))
    if page_index <= 0:
        return f'S-{n}'
    suffix = chr(ord('a') + min(25, page_index - 1))
    return f'S-{n}{suffix}'


def _load_tweaks(raw) -> dict[str, dict]:
    out = {}
    for key, v in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(v, dict):
            continue
        item = {}
        for axis in ('dx', 'dy'):
            try:
                val = round(max(-200.0, min(200.0, float(v.get(axis) or 0.0))), 3)
            except (TypeError, ValueError):
                continue
            if val:
                item[axis] = val
        if str(v.get('text') or '').strip():
            item.update(text=str(v['text']), base=str(v.get('base') or ''))
        if v.get('hide') is True:           # 刪除的尺寸
            item['hide'] = True
        if item:
            out[str(key)] = item
    return out


@dataclass
class LayoutBlock:
    """單一可拖曳出圖區塊（左下角座標 x, y 相對於該頁圖框左下角，單位 m）。"""

    id: str
    kind: str
    label: str
    page: int = 0
    x: float = 2.0
    y: float = 8.0
    width: float = 12.0
    height: float = 9.0
    visible: bool = True
    rotation: int = 0             # 0 / 90 / 180 / 270 度（逆時針）
    photo_filename: str = ''      # kind == 'photo' 時對應 05.otherPic 檔名
    photo_no_label: bool = False  # 照片標題指定不標 No.x
    ref: int = 0                  # 跨號（平面圖／側視圖：S1..Sn）或墩號（橋墩立面：P1..Pn-1）；0＝第 1 個
    group: str = ''               # 輸出分組（同一張圖依缺失標註的「輸出分組」重複出圖；空白＝預設圖面）
    custom_scale: float = 1.0     # 單一圖說個別縮放倍率（1.0＝依本頁比例；可個別放大／縮小）
    scale_x: float = 1.0          # 非等比寬度倍率（平面圖長橋用，不等於 scale_y 時圖名自動標 N.T.S.）
    scale_y: float = 1.0          # 非等比長度倍率（平面圖長橋用）
    custom_title: str = ''        # 使用者自訂圖面標題（空白＝使用系統預設圖名）
    tweaks: dict[str, dict] = field(default_factory=dict)   # 圖塊內文字與圖形的位移、斷句（見 cad/tweaks）
    # 橫式平面圖出圖時實測的 (橋寬, 橋面上下方固定留白)（m）；不存檔，未實測時以 width 估算
    flat: tuple[float, float] | None = field(default=None, compare=False, repr=False)
    # 側視圖（跨長）與直式平面、斷面、橋墩圖（橋寬）出圖時實測的 (圖形寬, 左右固定留白)（m）；
    # 沒有引線說明的圖不必預留右側文字寬度，只會比 width 小
    fit: tuple[float, float] | None = field(default=None, compare=False, repr=False)
    # 數量統計表出圖時實測的圖紙高度（m）：列數多或文字換行時往上增高；不存檔
    fit_h: float | None = field(default=None, compare=False, repr=False)
    # 其他圖面出圖時實測的 (圖紙高度, 當時的估算高度)（m）：估算不知道截斷、隱藏護欄與改過的跨長；不存檔
    fit_top: tuple[float, float] | None = field(default=None, compare=False, repr=False)

    def effective_size(self) -> tuple[float, float]:
        """套用個別縮放與非等比倍率，旋轉 90° 或 270° 時寬高互換。"""
        cs = max(0.05, min(5.0, float(self.custom_scale or 1.0)))
        sx = max(0.05, min(5.0, float(self.scale_x or 1.0)))
        sy = max(0.05, min(5.0, float(self.scale_y or 1.0)))
        w = round(self.width * cs * sx, 2)
        h = round(self.height * cs * sy, 2)
        if int(self.rotation) % 180 == 90:
            # width 含右側引線說明的預留寬度，轉成橫式會變成上方一大塊空白，故有實測值時以實測為準
            return h, round(self.flat[0] * cs * sx + self.flat[1], 2) if self.flat else w
        if self.fit_h:
            h = self.fit_h
        elif self.fit_top:          # 改比例後、重畫前先等比例換算
            h = round(h * self.fit_top[0] / self.fit_top[1], 2)
        if self.fit:
            w = min(w, round(self.fit[0] * cs * sx + self.fit[1], 2))
        return w, h

    def rotate_90(self) -> int:
        self.rotation = (int(self.rotation) + 90) % 360
        return self.rotation

    def to_dict(self) -> dict:
        d = {
            'id': self.id,
            'kind': self.kind,
            'label': self.label,
            'page': int(self.page),
            'x': round(float(self.x), 2),
            'y': round(float(self.y), 2),
            'width': round(float(self.width), 2),
            'height': round(float(self.height), 2),
            'visible': bool(self.visible),
            'rotation': int(self.rotation) % 360,
        }
        if self.photo_filename:
            d['photo_filename'] = self.photo_filename
        if self.photo_no_label:
            d['photo_no_label'] = True
        if self.ref:
            d['ref'] = int(self.ref)
        if self.group:
            d['group'] = self.group
        if abs(float(self.custom_scale or 1.0) - 1.0) > 1e-4:
            d['custom_scale'] = round(float(self.custom_scale), 3)
        if abs(float(self.scale_x or 1.0) - 1.0) > 1e-4:
            d['scale_x'] = round(float(self.scale_x), 3)
        if abs(float(self.scale_y or 1.0) - 1.0) > 1e-4:
            d['scale_y'] = round(float(self.scale_y), 3)
        if self.custom_title.strip():
            d['custom_title'] = self.custom_title.strip()
        if self.tweaks:
            d['tweaks'] = {k: dict(v) for k, v in self.tweaks.items()}
        return d

    def set_tweak(self, key: str, **values):
        """更新一項微調；位移歸零且沒有斷句時移除。"""
        self.tweaks = _load_tweaks({**self.tweaks, key: {**self.tweaks.get(key, {}), **values}})

    @property
    def ref_no(self) -> int:
        return max(1, int(self.ref or 1))

    @classmethod
    def from_dict(cls, raw: dict) -> 'LayoutBlock':
        kind = str(raw.get('kind') or BLOCK_NOTES)
        if kind == 'plan':
            kind = BLOCK_PLAN_LOWER
        rot = int(raw.get('rotation') or 0) % 360
        if rot not in VALID_ROTATIONS:
            rot = 0
        label, group = str(raw.get('label') or ''), str(raw.get('group') or '').strip()
        if is_girder_group(group):          # 舊檔「S33G2修復…」→「3G2修復…」
            label = re.sub(rf'S\d+(?={group}修復)', '', label)
        return cls(
            id=str(raw.get('id') or 'block'),
            kind=kind,
            label=label,
            page=max(0, int(raw.get('page') or 0)),
            x=round(float(raw.get('x') or 0.0), 2),
            y=round(float(raw.get('y') or 0.0), 2),
            width=max(1.0, round(float(raw.get('width') or 10.0), 2)),
            height=max(1.0, round(float(raw.get('height') or 8.0), 2)),
            visible=bool(raw.get('visible', True)),
            rotation=rot,
            photo_filename=str(raw.get('photo_filename') or ''),
            photo_no_label=bool(raw.get('photo_no_label')),
            ref=max(0, int(raw.get('ref') or 0)),
            group=group,
            custom_scale=max(0.05, min(5.0, float(raw.get('custom_scale') or 1.0))),
            scale_x=max(0.05, min(5.0, float(raw.get('scale_x') or 1.0))),
            scale_y=max(0.05, min(5.0, float(raw.get('scale_y') or 1.0))),
            custom_title=str(raw.get('custom_title') or '').strip(),
            tweaks=_load_tweaks(raw.get('tweaks')),
        )


@dataclass
class SheetLayoutPlan:
    """整座橋的多頁出圖排版計畫。"""

    scale: int = 100
    page_count: int = 1
    blocks: list[LayoutBlock] = field(default_factory=list)
    notes_text: str = ''          # 使用者自訂通則說明（空白＝使用標準說明）
    auto_note: str = field(default='', compare=False)       # 依缺失構件產生的標準說明（不存檔）；出圖與說明框高度共用
    note_parts: str | None = field(default=None, compare=False)     # 說明標籤 [鋼筋外露構件] 的內容（不存檔）；None＝還沒計算
    confirmed_pages: list[int] = field(default_factory=list)   # 已確認配置的圖頁（0＝S-1）
    detail_h_girder_cm: int = DEFAULT_DETAIL_H_CM        # 修復示意圖：主梁側面修補高度 H
    detail_h_slab_cm: int = DEFAULT_DETAIL_SLAB_H_CM     # 修復示意圖：橋面板側面修補高度 h
    detail_bend_cm: dict[str, int] = field(default_factory=dict)     # 端／中隔梁彎折長度 (cm)；主梁、橋面板用上面的 H、h
    detail_positions: dict[str, str] = field(default_factory=dict)   # 各局部斷面修補位置（local_detail.POSITIONS；未列＝自動）
    detail_rail_segments: list[str] = field(default_factory=list)    # 護欄斷面點選畫剖面線的線段 id
    detail_merge_railing: bool = False                   # 橋面板懸臂端與護欄斷面合併為一張
    detail_texts: dict[str, dict] = field(default_factory=dict)      # 自訂的圖名、註解、構件名稱 {圖面鍵: {title, note, note_base, labels}}
    side_show_railing: bool = True                       # 側視圖是否繪製橋護欄（False＝隱藏護欄，僅畫橋面板＋主梁）
    section_show_railing: bool = True                    # 橫斷面圖（含 A1／A2 橋台）是否繪製橋護欄
    qty_edits: list[dict] = field(default_factory=list)  # 數量統計表編輯過的列（見 qty_table.edited_rows；空白＝全部自動）
    leader_tip: str = TIP_ARROW                          # 引線在缺失端的符號：箭頭或圓點（個別標註可另設）
    owner: str = ''                                      # 所屬橋梁「工作表｜橋名」（見 layout_owner；空白＝舊檔或尚未確認）
    side_break_m: float = DEFAULT_SIDE_BREAK_M           # 側視圖水平折斷線：主梁底以下顯示深度（m；0＝不截斷，畫至地面）
    abut_break_m: float = 0.0                            # 橋台立面圖折斷線：主梁底以下顯示深度（m；0＝不折斷）
    pier_break_m: float = 0.0                            # 橋墩立面／側視圖折斷線：帽梁底以下顯示深度（m；0＝不折斷）

    def detail_bend(self, key: str) -> int:
        """局部斷面圖的自訂彎折長度（cm）。"""
        if key == 'detail_girder_sides':
            return int(self.detail_h_girder_cm)
        if key == 'detail_slab_sides':
            return int(self.detail_h_slab_cm)
        return int(self.detail_bend_cm.get(key) or DEFAULT_DETAIL_H_CM)

    def detail_block(self, key: str) -> LayoutBlock | None:
        """局部斷面（或主梁、橋面板修復示意圖）對應的排版區塊。"""
        if key == BLOCK_SECTION_DETAIL:
            return self.block_of(BLOCK_SECTION_DETAIL)
        ref = LOCAL_DETAIL_BY_KEY.get(key, (0, ''))[0]
        return next((b for b in self.blocks if b.kind == BLOCK_LOCAL_DETAIL and b.ref_no == ref), None)

    def detail_text_of(self, key: str) -> dict:
        """該圖的自訂文字；排版頁「圖名」欄填過的以該欄為準。"""
        out = dict(self.detail_texts.get(key) or {})
        blk = self.detail_block(key)
        if blk is not None and blk.custom_title.strip():
            out['title'] = blk.custom_title.strip()
        return out

    def set_detail_text(self, key: str, texts: dict) -> None:
        self.detail_texts = {k: v for k, v in self.detail_texts.items() if k != key}
        if texts:
            self.detail_texts[key] = dict(texts)
        blk = self.detail_block(key)
        if blk is not None:
            blk.custom_title = str(texts.get('title') or '')

    def placed_details(self) -> set[str]:
        """已插入圖頁的局部斷面圖。"""
        return {LOCAL_DETAIL_BY_REF[b.ref_no][0] for b in self.blocks if b.kind == BLOCK_LOCAL_DETAIL and b.visible and b.ref_no in LOCAL_DETAIL_BY_REF}

    def copy_detail_settings(self, other: 'SheetLayoutPlan') -> None:
        """沿用另一份排版的局部斷面設定（重新排版時不遺失）。"""
        self.detail_h_girder_cm, self.detail_h_slab_cm = other.detail_h_girder_cm, other.detail_h_slab_cm
        self.detail_bend_cm, self.detail_positions = dict(other.detail_bend_cm), dict(other.detail_positions)
        self.detail_rail_segments, self.detail_merge_railing = list(other.detail_rail_segments), other.detail_merge_railing
        self.detail_texts = {k: t for k in (*LOCAL_DETAIL_BY_KEY, BLOCK_SECTION_DETAIL) if (t := other.detail_text_of(k))}
        self.qty_edits = copy.deepcopy(other.qty_edits)
        self.leader_tip = other.leader_tip
        self.side_break_m, self.abut_break_m, self.pier_break_m = other.side_break_m, other.abut_break_m, other.pier_break_m
        self.side_show_railing, self.section_show_railing = other.side_show_railing, other.section_show_railing

    @property
    def general_note(self) -> str:
        return resolve(self.notes_text.strip('\n'), self.note_parts) if self.notes_text.strip() else self.auto_note or DEFAULT_GENERAL_NOTE

    @property
    def draw_rect(self) -> tuple[float, float, float, float]:
        """黃色內框（可繪圖範圍）(x0, y0, x1, y1)，相對頁面左下角。"""
        k = self.k
        return (round(BASE_DRAW_X0 * k, 3), round(BASE_DRAW_Y0 * k, 3),
                round(BASE_DRAW_X1 * k, 3), round(BASE_DRAW_Y1 * k, 3))

    @property
    def pe_seal_rect(self) -> tuple[float, float, float, float]:
        """右下角「技師執業圖記」自動避讓區 (x0, y0, x1, y1)，相對頁面左下角。"""
        k = self.k
        return (round(BASE_SEAL_X0 * k, 3), round(BASE_SEAL_Y0 * k, 3),
                round(BASE_SEAL_X1 * k, 3), round(BASE_SEAL_Y1 * k, 3))

    def block_hits_seal(self, b: 'LayoutBlock') -> bool:
        sx0, sy0, sx1, sy1 = self.pe_seal_rect
        bw, bh = b.effective_size()
        ox = min(b.x + bw, sx1) - max(b.x, sx0)
        oy = min(b.y + bh, sy1) - max(b.y, sy0)
        return ox > 0.35 and oy > 0.35

    def block_out_of_frame(self, b: 'LayoutBlock') -> bool:
        x0, y0, x1, y1 = self.draw_rect
        bw, bh = b.effective_size()
        return b.x < x0 - 0.05 or b.x + bw > x1 + 0.05 or b.y < y0 - 0.05 or b.y + bh > y1 + 0.05

    def clamp_into_frame(self, b: 'LayoutBlock', x: float, y: float) -> tuple[float, float]:
        """拖曳時鎖定在黃色內框內（區塊比內框大時貼齊左／上緣）。"""
        x0, y0, x1, y1 = self.draw_rect
        bw, bh = b.effective_size()
        x = x0 if bw >= x1 - x0 else min(max(x, x0), x1 - bw)
        y = y1 - bh if bh >= y1 - y0 else min(max(y, y0), y1 - bh)
        return round(x, 2), round(y, 2)

    @property
    def k(self) -> float:
        return float(self.scale) / 100.0

    @property
    def sheet_width_m(self) -> float:
        return round(BASE_SHEET_W_M * self.k, 2)

    @property
    def sheet_height_m(self) -> float:
        return round(BASE_SHEET_H_M * self.k, 2)

    @property
    def title_bar_h_m(self) -> float:
        return round(BASE_TITLE_BAR_H_M * self.k, 2)

    @property
    def page_step_y_m(self) -> float:
        return round(BASE_PAGE_STEP_Y_M * self.k, 2)

    def block_of(self, kind: str) -> LayoutBlock | None:
        """該種類的預設圖面（不含輸出分組的重複圖面）。"""
        return next((b for b in self.blocks if b.kind == kind and not b.group),
                    next((b for b in self.blocks if b.kind == kind), None))

    def blocks_of(self, kind: str) -> list[LayoutBlock]:
        return [b for b in self.blocks if b.kind == kind]

    def blocks_on_page(self, page: int) -> list[LayoutBlock]:
        return [b for b in self.blocks if b.visible and b.page == page]

    def model_origin_of_page(self, page: int) -> tuple[float, float]:
        """第 page 頁圖框左下角在模型空間的座標 (ox, oy)。"""
        return 0.0, round(-int(page) * self.page_step_y_m, 2)

    def block_model_origin(self, block: LayoutBlock) -> tuple[float, float]:
        px, py = self.model_origin_of_page(block.page)
        return round(px + block.x, 2), round(py + block.y, 2)

    def check_issues(self) -> list[str]:
        """檢查是否有區塊超出黃色內框（可繪圖範圍）或同頁區塊重疊。"""
        issues: list[str] = []
        for p in range(self.page_count):
            vis = self.blocks_on_page(p)
            p_tag = page_code(p)
            for b in vis:
                if self.block_out_of_frame(b):
                    issues.append(f'{p_tag}「{b.label}」超出有效圖框範圍')
                if self.block_hits_seal(b):
                    issues.append(f'{p_tag}「{b.label}」壓到右下角技師執業圖記區')
            for i in range(len(vis)):
                a = vis[i]
                aw, ah = a.effective_size()
                for j in range(i + 1, len(vis)):
                    c = vis[j]
                    cw, ch = c.effective_size()
                    ox = min(a.x + aw, c.x + cw) - max(a.x, c.x)
                    oy = min(a.y + ah, c.y + ch) - max(a.y, c.y)
                    if ox > 0.25 and oy > 0.25:
                        issues.append(f'{p_tag}「{a.label}」與「{c.label}」重疊')
        return issues

    def to_dict(self) -> dict:
        return {
            'schema': 'bridgerepair.sheet_layout/2',
            **({'owner': self.owner} if self.owner else {}),
            'scale': int(self.scale),
            'page_count': int(self.page_count),
            'sheet_width_m': self.sheet_width_m,
            'sheet_height_m': self.sheet_height_m,
            'blocks': [b.to_dict() for b in self.blocks],
            'notes_text': self.notes_text,
            'confirmed_pages': sorted({int(p) for p in self.confirmed_pages if 0 <= int(p) < self.page_count}),
            'detail_h_girder_cm': int(self.detail_h_girder_cm),
            'detail_h_slab_cm': int(self.detail_h_slab_cm),
            'detail_bend_cm': {str(k): int(v) for k, v in (self.detail_bend_cm or {}).items()},
            'detail_rail_segments': [str(x) for x in self.detail_rail_segments or []],
            'detail_merge_railing': bool(self.detail_merge_railing),
            'detail_positions': {str(k): str(v) for k, v in (self.detail_positions or {}).items() if str(k) in LOCAL_DETAIL_BY_KEY},
            **({'detail_texts': copy.deepcopy(self.detail_texts)} if self.detail_texts else {}),
            **({'qty_edits': copy.deepcopy(self.qty_edits)} if self.qty_edits else {}),
            'leader_tip': self.leader_tip,
            'side_show_railing': bool(self.side_show_railing),
            'side_break_m': round(float(self.side_break_m), 3),
            **{k: round(float(v), 3) for k, v in (('abut_break_m', self.abut_break_m), ('pier_break_m', self.pier_break_m)) if v > 0},
            'section_show_railing': bool(self.section_show_railing),
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'SheetLayoutPlan':
        sc = int(raw.get('scale') or 100)
        if sc not in VALID_SCALES:
            sc = 100
        blocks = _upgrade_blocks([LayoutBlock.from_dict(x) for x in (raw.get('blocks') or []) if isinstance(x, dict)])
        max_p = max((b.page for b in blocks), default=0)
        pc = max(1, int(raw.get('page_count') or 1), max_p + 1)
        conf = []
        for x in raw.get('confirmed_pages') or []:
            try:
                if 0 <= int(x) < pc:
                    conf.append(int(x))
            except (TypeError, ValueError):
                continue
        return cls(owner=str(raw.get('owner') or ''), scale=sc, page_count=pc, blocks=blocks, notes_text=str(raw.get('notes_text') or ''),
                   confirmed_pages=sorted(set(conf)),
                   detail_h_girder_cm=_int_cm(raw.get('detail_h_girder_cm'), DEFAULT_DETAIL_H_CM),
                   detail_h_slab_cm=_int_cm(raw.get('detail_h_slab_cm'), DEFAULT_DETAIL_SLAB_H_CM),
                   detail_bend_cm={str(k): _int_cm(v, DEFAULT_DETAIL_H_CM) for k, v in (raw.get('detail_bend_cm') or {}).items() if str(k) in LOCAL_DETAIL_BY_KEY},
                   detail_rail_segments=[str(x) for x in raw.get('detail_rail_segments') or []],
                   detail_merge_railing=bool(raw.get('detail_merge_railing', False)),
                   detail_positions={str(k): _OLD_POSITIONS.get(str(v), str(v)) for k, v in (raw.get('detail_positions') or {}).items()
                                     if str(k) in LOCAL_DETAIL_BY_KEY},
                   detail_texts=_load_detail_texts(raw.get('detail_texts')),
                   qty_edits=load_edits(raw.get('qty_edits')),
                   leader_tip=load_leader_tip(raw.get('leader_tip')) or TIP_ARROW,
                   side_show_railing=bool(raw.get('side_show_railing', True)),
                   side_break_m=normalize_side_break_m(raw.get('side_break_m', DEFAULT_SIDE_BREAK_M)),
                   abut_break_m=normalize_side_break_m(raw.get('abut_break_m', 0)), pier_break_m=normalize_side_break_m(raw.get('pier_break_m', 0)),
                   section_show_railing=bool(raw.get('section_show_railing', True)))


def _load_detail_texts(raw) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for key, t in (raw.items() if isinstance(raw, dict) else ()):
        if key not in LOCAL_DETAIL_BY_KEY and key != BLOCK_SECTION_DETAIL or not isinstance(t, dict):
            continue
        item: dict = {k: str(t[k]) for k in ('title', 'note', 'note_base') if isinstance(t.get(k), str)}
        if isinstance(t.get('labels'), dict) and t['labels']:
            item['labels'] = {str(k): str(v) for k, v in t['labels'].items()}
        if item:
            out[key] = item
    return out


def _upgrade_blocks(blocks: list[LayoutBlock]) -> list[LayoutBlock]:
    """舊排版檔：「圖面N」平面圖併回同跨的平面圖（該跨尚未出圖時沿用其位置），並更新改名的圖面標籤。"""
    out = [b for b in blocks if not (b.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER) and is_plan_page_group(b.group))]
    for b in blocks:
        if b in out or not b.visible:
            continue
        base = next((x for x in out if x.kind == b.kind and x.ref_no == b.ref_no and not x.group), None)
        if base is not None and base.visible:
            continue
        if base is not None:
            out.remove(base)
        b.id, b.group = block_id_for(b.kind, b.ref_no), ''
        out.append(b)
    for b in out:
        if b.kind in (BLOCK_SECTION_ABUT, BLOCK_ABUT_ELEV, BLOCK_LOCAL_DETAIL):
            b.label = _block_label(DrawingItem(b.id, b.kind, b.ref_no, '', drawing_title(b.kind, b.ref_no)), b.width, b.height)
    return out


def _int_cm(v, default: int) -> int:
    try:
        return max(1, min(500, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


def _char_w(ch: str) -> float:
    """標楷體字寬（相對字高）：依 ZWCAD 實際出圖量得，全形 1.40、半形 0.70。"""
    return KAIU_EM if ord(ch) > 0x2E7F else KAIU_EM / 2.0


def text_w(text: str, char_h: float) -> float:
    """一行標楷體文字在 CAD 的寬度。"""
    return sum(map(_char_w, text)) * char_h


def mtext_line_count(text: str, char_h: float, width: float) -> int:
    """估算 MTEXT 在指定寬度下自動換行後的總行數。"""
    import math

    total = 0
    avail = max(char_h, float(width))
    for para in str(text).split('\n'):
        w = sum(_char_w(c) for c in para) * char_h
        total += max(1, math.ceil(w / avail - 1e-9))
    return total


def mtext_height(text: str, char_h: float, width: float) -> float:
    n = mtext_line_count(text, char_h, width)
    return round(char_h + (n - 1) * char_h * MTEXT_LINE_FACTOR, 3)


def wrap_note(text: str, char_h: float, width: float) -> str:
    """通則說明依 CAD 字寬先斷好行（中文長行在排版預覽不會自動折行）。"""
    from .cad.callouts import wrap_text_lines
    return '\n'.join(wrap_text_lines(text, width, lambda t: text_w(t, char_h)))


def notes_required_height(plan: 'SheetLayoutPlan', width: float, annotation_count: int = 0,
                          listed_count: int = 0) -> float:
    """說明區塊依通則文字長度所需的高度（僅輸出「編輯說明」內文字，不混入未繪出缺失明細）。"""
    k = plan.k
    h = 0.6 * k + mtext_height(wrap_note(plan.general_note, NOTE_TEXT_H * k, width), NOTE_TEXT_H * k, 1e9) + 0.6 * k
    return round(h, 2)


def fit_notes_block(plan: 'SheetLayoutPlan', annotation_count: int = 0, listed_count: int = 0) -> bool:
    """依說明文字長度自動調整說明區塊高度（寬度保留使用者設定），在位置圖正下方時保持上緣往下長、否則往上長並鎖在黃色內框內。"""
    blk = plan.block_of(BLOCK_NOTES)
    if blk is None:
        return False
    k = plan.k
    blk.width = round(max(NOTES_MIN_W * k, blk.width), 2)
    need = notes_required_height(plan, blk.width, annotation_count, listed_count)
    if abs(need - blk.height) < 0.01:
        return False
    old_top = blk.y + blk.height
    blk.height = need
    _, y0, _, y1 = plan.draw_rect
    loc = plan.block_of(BLOCK_LOCATION)
    if loc is not None and loc.visible and loc.page == blk.page and abs(loc.x - blk.x) < 4.0 * k and old_top <= loc.y + 0.5 * k:
        top_limit = min(old_top, loc.y - 0.8 * k)
        blk.y = round(max(y0, min(top_limit - need, y1 - need)), 2)
    else:
        blk.y = round(max(y0, min(blk.y, y1 - need)), 2)
    return True


def _default_photo_slot(
    idx: int,
    k: float,
    sh: float,
    *,
    continuation: bool = False,
    total_on_page: int = 0,
) -> tuple[float, float, float, float]:
    """依 0.dxf 固定照片網格計算格位（每頁位置圖與照片頂緣／欄距完全一致）：
    - 首頁 (continuation=False)：右上固定 2×3 網格（上限 6 張，嚴禁排成 L 形）
    - 續頁 (continuation=True)：頂部單列（4 張時寬 15.0m 均分；5 張時比照 S-5a 寬 13.8m 單列 5 張不拆孤兒頁）
    """
    ph = round((BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k, 2)
    if continuation:
        if total_on_page == 5:
            cols = 5
            pw = round(13.8 * k, 2)
            step = 14.8 * k
            x_start = 2.2 * k
        else:
            cols = 4
            pw = round(BASE_PHOTO_W_M * k, 2)
            step = (BASE_PHOTO_W_M + 3.4) * k
            x_start = 2.2 * k
        col = idx % cols
        row = idx // cols
        x0 = round(x_start + col * step, 2)
        top_y = sh - 1.25 * k - row * (BASE_PHOTO_PITCH_Y_M * k)
        y0 = round(top_y - ph, 2)
        return x0, y0, pw, ph
    pw = round(BASE_PHOTO_W_M * k, 2)
    col = idx % 3
    row = idx // 3
    x0 = round((24.6 + col * (BASE_PHOTO_W_M + 1.5)) * k, 2)
    top_y = sh - 1.25 * k - row * (BASE_PHOTO_PITCH_Y_M * k)
    y0 = round(top_y - ph, 2)
    return x0, y0, pw, ph


def rename_photo_blocks(plan: SheetLayoutPlan, names: dict[str, str]) -> int:
    """照片改名後，排版框跟著原本那張照片（一次換完，01→02、02→03 這類連續改名才不會錯位）。回傳更新數。"""
    low = {k.lower(): v for k, v in names.items()}
    hit = [b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename.lower() in low]
    for b in hit:
        b.photo_filename = low[b.photo_filename.lower()]
    return len(hit)


def sync_photo_blocks(plan: SheetLayoutPlan, photos: list[dict]) -> bool:
    """當 05.otherPic 照片新增、刪除或更名時，即時同步排版中的獨立照片區塊（保留已拖曳位置）；新照片不自動插入。"""
    k = plan.k
    sh = plan.sheet_height_m
    existing_by_fn = {
        b.photo_filename: b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename
    }
    # 舊版單一照片群組自動移除改為逐張框
    non_photo = [b for b in plan.blocks if b.kind not in (BLOCK_PHOTO, BLOCK_PHOTOS)]
    old_photos = [b for b in plan.blocks if b.kind == BLOCK_PHOTO]

    new_photo_blocks: list[LayoutBlock] = []
    for idx, ph in enumerate(photos):
        fn = str(ph.get('filename') or f'photo_{idx + 1}')
        cap = str(ph.get('caption') or Path(fn).stem)
        short_cap = cap if len(cap) <= 18 else (cap[:17] + '…')
        lbl = f'📷 {short_cap}'
        if fn in existing_by_fn:
            blk = existing_by_fn[fn]
            blk.label = lbl
            new_photo_blocks.append(blk)
        elif idx < len(old_photos) and old_photos[idx].photo_filename not in {str(p.get('filename') or '') for p in photos}:
            # 同數量改名情境：沿用原位置並更新檔名與標題
            blk = old_photos[idx]
            blk.photo_filename, blk.photo_no_label = fn, False
            blk.label = lbl
            new_photo_blocks.append(blk)
        else:
            if idx < 6:
                px, py, pw, ph_h = _default_photo_slot(idx, k, sh, continuation=False)
                page = 0
            else:
                sub_idx = idx - 6
                page = 0
                px, py, pw, ph_h = _default_photo_slot(sub_idx % 4, k, sh, continuation=True)
            new_photo_blocks.append(LayoutBlock(
                id=f'photo_{idx + 1}',
                kind=BLOCK_PHOTO,
                label=lbl,
                page=page,
                x=px,
                y=py,
                width=pw,
                height=ph_h,
                visible=False,
                photo_filename=fn,
            ))

    # 重新編號 photo_1..photo_n 確保 id 唯一
    for i, b in enumerate(new_photo_blocks, 1):
        b.id = f'photo_{i}'

    # 將照片區塊插在位置圖後面
    loc_idx = next((i for i, b in enumerate(non_photo) if b.kind == BLOCK_LOCATION), -1)
    if loc_idx >= 0:
        plan.blocks = non_photo[:loc_idx + 1] + new_photo_blocks + non_photo[loc_idx + 1:]
    else:
        plan.blocks = new_photo_blocks + non_photo
    return True


@dataclass(frozen=True)
class _SheetGeom:
    """build_default_layout 各區共用的圖紙尺寸（依比例 k 換算後，m）與橋梁全寬／跨長。"""
    k: float
    sw: float
    sh: float
    tbh: float
    pad: float
    fw: float
    sl: float
    zone_c_x: float
    safe_right_x: float


def build_default_layout(
    *,
    full_width_m: float,
    span_length_m: float,
    span_count: int = 1,
    girder_height_m: float = 1.0,
    pier_height_m: float = 3.5,
    photo_count: int = 0,
    photos: list[dict] | None = None,
    annotation_count: int = 0,
    scale: int = 100,
    callout_kinds=(),
) -> SheetLayoutPlan:
    """依 乾淨圖框.dxf 標準紅框與工程師做圖習慣產出初始排版（每張照片獨立框、上/下構平面圖分離、可選左/右側視圖）。"""
    scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    sw = round(BASE_SHEET_W_M * k, 2)
    sh = round(BASE_SHEET_H_M * k, 2)
    tbh = round(BASE_TITLE_BAR_H_M * k, 2)
    pad = round(2.2 * k, 2)

    fw = max(2.0, float(full_width_m or 8.5))
    sl = max(3.0, float(span_length_m or 15.0))
    gh = max(0.0, float(girder_height_m or 0.0))
    total_elev_h = max(2.2, gh + 1.6)
    zone_c_x = round(24.6 * k, 2)
    safe_right_x = round(BASE_SEAL_X0 * k - 0.8 * k, 2)
    g = _SheetGeom(k=k, sw=sw, sh=sh, tbh=tbh, pad=pad, fw=fw, sl=sl, zone_c_x=zone_c_x, safe_right_x=safe_right_x)

    sec_w, sec_h = _block_size(BLOCK_SECTION, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    plan_w, plan_h = _block_size(BLOCK_PLAN_LOWER, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    pier_w, pier_h = _block_size(BLOCK_PIER, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    side_w, side_h = _block_size(BLOCK_SIDE_LEFT, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    co = round(CALLOUT_RESERVE_W_M * k, 2)
    ck = set(callout_kinds or ())
    lo_plan_w = round(plan_w + (co if BLOCK_PLAN_LOWER in ck else 0.0), 2)
    up_plan_w = round(plan_w + (co if BLOCK_PLAN_UPPER in ck else 0.0), 2)
    if BLOCK_SECTION in ck:
        sec_w = round(sec_w + co, 2)
    if BLOCK_PIER in ck:
        pier_w = round(pier_w + co, 2)
    side_l_w = round(side_w + (co if BLOCK_SIDE_LEFT in ck else 0.0), 2)
    side_r_w = round(side_w + (co if BLOCK_SIDE_RIGHT in ck else 0.0), 2)

    # 1. Zone A：位置圖（左上角，21.17 × 15.88 + 底部標題／經緯度／參考地標 3.0）
    loc_w = round(BASE_LOC_W_M * k, 2)
    loc_h = round((BASE_LOC_H_M + 3.0) * k, 2)
    loc_x = round(1.20 * k, 2)
    loc_y = round(sh - 1.25 * k - loc_h, 2)

    blocks: list[LayoutBlock] = [
        LayoutBlock(
            id='location', kind=BLOCK_LOCATION, label='📍 橋梁位置圖＋座標＋指北針',
            page=0, x=loc_x, y=loc_y, width=loc_w, height=loc_h, visible=True,
        )
    ]

    # 2. Zone B：獨立照片區塊（首頁右上固定 2×3 上限 6 張；第 7 張起進續頁頂部單列 4 張，嚴禁排成 L 形）
    page_count, photo_list, photo_min_y = _layout_photo_blocks(blocks, g, loc_y, photo_count, photos)

    # 3. Zone A2：通則說明（北港 1130 固定放左上位置圖正下方，徹底解放右下角給拉線走廊且永不壓技師圖記）
    notes_w = loc_w
    notes_h = round(8.0 * k, 2)
    notes_x = loc_x
    notes_y = round(max(BASE_DRAW_Y0 * k + 0.6 * k, loc_y - 1.0 * k - notes_h), 2)
    notes_blk = LayoutBlock(
        id='notes', kind=BLOCK_NOTES,
        label=f'📝 維修說明與通則 ({annotation_count}筆)' if annotation_count else '📝 通則說明',
        page=0, x=notes_x, y=notes_y, width=notes_w, height=notes_h, visible=True,
    )

    # 4. Zone C 剩餘下方空間評估（右欄 x >= 24.6*k，避開右下角技師執業圖記）
    top_used_y = (photo_min_y if photo_list else sh - 1.5 * k) - 1.2 * k
    avail_bot_h = max(0.0, top_used_y - (tbh + 1.0 * k))

    # 4a. 橋面平面圖（上構：路面＋護欄）
    lo_page, lo_x, page_count = _layout_plan_blocks(blocks, g, avail_bot_h, lo_plan_w, page_count, plan_h, up_plan_w)

    # 4c. 橫斷面圖（優先收於左側 Zone A2 說明正下方，不與右側拉線與技師圖記互搶）
    page_count = _layout_section_block(blocks, g, lo_page, lo_plan_w, lo_x, loc_w, loc_x, notes_y, page_count,
                                       sec_h, sec_w, top_used_y)

    # 4d. 多跨橋梁才有橋墩立面圖（單跨完全不加入）
    page_count = _layout_pier_and_side_blocks(blocks, g, page_count, pier_h, pier_w, side_h, side_l_w, side_r_w, span_count)

    blocks.append(notes_blk)
    plan = SheetLayoutPlan(scale=scale, page_count=page_count, blocks=blocks)
    _label_multi_span_refs(plan, span_count)
    fit_notes_block(plan, annotation_count)
    # 說明框依通則調整高度後，確保與 Zone A2 橫斷面不重疊
    _keep_section_clear_of_notes(plan, g, notes_blk)
    return plan


def build_initial_layout(**context) -> SheetLayoutPlan:
    """新橋（或恢復預設）的排版：只放位置圖，其餘圖面與照片留在清單由使用者自行勾選插入。"""
    plan = build_default_layout(**context)
    for b in plan.blocks:
        if b.kind != BLOCK_LOCATION:
            b.visible, b.page = False, 0
    plan.page_count = 1
    return plan


def layout_at_scale(plan: SheetLayoutPlan, scale: int, context: dict) -> SheetLayoutPlan:
    """同一份排版改用另一個比例：勾選的圖面與位置保留；還只有位置圖時依新比例重新產生圖框內的預設尺寸。"""
    out = copy.deepcopy(plan)
    out.scale = scale
    if [b.kind for b in plan.blocks if b.visible] == [BLOCK_LOCATION] and plan.page_count == 1:
        out.blocks = build_initial_layout(**context, scale=scale).blocks
    return out


def _layout_photo_blocks(blocks, g, loc_y, photo_count, photos):
    """Zone B：獨立照片區塊（首頁右上固定 2×3 上限 6 張；第 7 張起進續頁頂部單列 4 張，嚴禁排成 L 形）。"""
    k, sh = g.k, g.sh
    photo_list = list(photos) if photos is not None else [
        {'filename': f'photo_{i + 1}.jpg', 'caption': f'現場照片({i + 1})'} for i in range(max(0, int(photo_count or 0)))
    ]
    page_count = 1
    photo_min_y = loc_y
    for idx, ph in enumerate(photo_list):
        fn = str(ph.get('filename') or f'photo_{idx + 1}.jpg')
        cap = str(ph.get('caption') or Path(fn).stem)
        short_cap = cap if len(cap) <= 18 else (cap[:17] + '…')
        if idx < 6:
            px, py, pw, ph_h = _default_photo_slot(idx, k, sh, continuation=False)
            p_page = 0
            photo_min_y = min(photo_min_y, py)
        else:
            sub_idx = idx - 6
            p_page = 1 + sub_idx // 4
            page_count = max(page_count, p_page + 1)
            px, py, pw, ph_h = _default_photo_slot(sub_idx % 4, k, sh, continuation=True)
        blocks.append(LayoutBlock(
            id=f'photo_{idx + 1}', kind=BLOCK_PHOTO, label=f'📷 {short_cap}',
            page=p_page, x=px, y=py, width=pw, height=ph_h, visible=True,
            photo_filename=fn,
        ))
    return page_count, photo_list, photo_min_y

def _layout_plan_blocks(blocks, g, avail_bot_h, lo_plan_w, page_count, plan_h, up_plan_w):
    """Zone C：橋面平面圖（上構）與橋面板平面圖（下構），放得下時收在首頁下方，否則移到第 2 頁。"""
    k, sh, tbh, pad, fw, sl, zone_c_x, safe_right_x = g.k, g.sh, g.tbh, g.pad, g.fw, g.sl, g.zone_c_x, g.safe_right_x
    up_fits_p0 = (plan_h <= avail_bot_h and zone_c_x + up_plan_w <= safe_right_x)
    if up_fits_p0:
        up_page, up_x, up_y = 0, zone_c_x, round(tbh + 1.0 * k, 2)
    else:
        page_count = max(page_count, 2)
        up_page, up_x, up_y = 1, round(2.2 * k, 2), round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_upper', kind=BLOCK_PLAN_UPPER,
        label=f'🛣 橋面平面圖(上構：路面＋護欄) ({fw:.1f}×{sl:.1f}m)',
        page=up_page, x=up_x, y=up_y, width=up_plan_w, height=plan_h, visible=True,
    ))

    # 4b. 橋面板平面圖（下構：主梁＋隔梁）
    lo_cand_x = round(up_x + up_plan_w + 3.0 * k, 2)
    if up_page == 0 and plan_h <= avail_bot_h and lo_cand_x + lo_plan_w <= safe_right_x:
        lo_page, lo_x, lo_y = 0, lo_cand_x, round(tbh + 1.0 * k, 2)
    else:
        page_count = max(page_count, 2)
        lo_page = 1
        lo_x = round(up_x + up_plan_w + 3.0 * k, 2) if up_page == 1 else round(2.2 * k, 2)
        lo_y = round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_lower', kind=BLOCK_PLAN_LOWER,
        label=f'🗺 橋面板平面圖(下構：主梁＋隔梁) ({fw:.1f}×{sl:.1f}m)',
        page=lo_page, x=lo_x, y=lo_y, width=lo_plan_w, height=plan_h, visible=True,
    ))
    return lo_page, lo_x, page_count

def _layout_section_block(blocks, g, lo_page, lo_plan_w, lo_x, loc_w, loc_x, notes_y, page_count, sec_h, sec_w,
                          top_used_y):
    """橫斷面圖：優先收於左側 Zone A2 說明正下方，其次首頁右側，否則第 2 頁。"""
    k, sw, sh, pad, fw, safe_right_x = g.k, g.sw, g.sh, g.pad, g.fw, g.safe_right_x
    if sec_w <= loc_w + 1.0 * k and sec_h <= (notes_y - (BASE_DRAW_Y0 * k + 1.2 * k)):
        sec_page, sec_x, sec_y = 0, loc_x, round(BASE_DRAW_Y0 * k + 0.8 * k, 2)
    else:
        sec_cand_x = round(lo_x + lo_plan_w + 2.5 * k, 2)
        if lo_page == 0 and sec_h <= max(0.0, top_used_y - (BASE_SEAL_Y1 * k + 0.5 * k)) and sec_cand_x + sec_w <= sw - pad:
            sec_page, sec_x, sec_y = 0, sec_cand_x, round(BASE_SEAL_Y1 * k + 0.6 * k, 2)
        else:
            page_count = max(page_count, 2)
            sec_page = 1
            sec_x = round(min(safe_right_x - sec_w, max(2.2 * k, lo_x + lo_plan_w + 3.0 * k)), 2)
            sec_y = round(max(BASE_SEAL_Y1 * k + 0.6 * k, sh - pad - sec_h), 2)
    blocks.append(LayoutBlock(
        id='section', kind=BLOCK_SECTION, label=f'📐 S1 橫斷面圖 ({fw:.1f}m)',
        page=sec_page, x=sec_x, y=sec_y, width=sec_w, height=sec_h, visible=True,
    ))
    return page_count

def _layout_pier_and_side_blocks(blocks, g, page_count, pier_h, pier_w, side_h, side_l_w, side_r_w, span_count):
    """多跨橋梁的橋墩立面圖（單跨不加入），以及預設隱藏的左／右側視圖。"""
    k, tbh, sl, safe_right_x = g.k, g.tbh, g.sl, g.safe_right_x
    if span_count >= 2:
        pier_page = 1 if page_count >= 2 else 0
        pier_x = round(2.2 * k, 2)
        pier_y = round(tbh + 1.2 * k, 2)
        if pier_page == 0:
            page_count = max(page_count, 2)
            pier_page = 1
        blocks.append(LayoutBlock(
            id='pier', kind=BLOCK_PIER, label='🏛 橋墩立面圖',
            page=pier_page, x=pier_x, y=pier_y, width=pier_w, height=pier_h, visible=True,
        ))

    # 4e. 左側視圖／右側視圖（預設勾選關閉，需要標註側面劣化時一鍵勾選加入）
    side_page = max(1, page_count - 1) if page_count >= 2 else 0
    blocks.append(LayoutBlock(
        id='side_left', kind=BLOCK_SIDE_LEFT, label=f'📏 左側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(2.2 * k, 2), y=round(tbh + 1.5 * k, 2),
        width=side_l_w, height=side_h, visible=False,
    ))
    blocks.append(LayoutBlock(
        id='side_right', kind=BLOCK_SIDE_RIGHT, label=f'📏 右側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(min(safe_right_x - side_r_w, 2.2 * k + side_l_w + 2.5 * k), 2), y=round(tbh + 1.5 * k, 2),
        width=side_r_w, height=side_h, visible=False,
    ))
    return page_count

def _label_multi_span_refs(plan, span_count):
    """多跨：預設圖面為第 1 跨／P1，標籤加上跨號、墩號。"""
    if span_count >= 2:   # 多跨：預設圖面為第 1 跨／P1，標籤加上跨號、墩號
        for b in plan.blocks:
            if b.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
                b.ref = 1
                b.label = b.label.replace(' ', ' S1 ', 1)
            elif b.kind == BLOCK_PIER:
                b.ref = 1
                b.label = '🏛 P1 橋墩立面圖（正面）'

def _keep_section_clear_of_notes(plan, g, notes_blk):
    """說明框依通則調整高度後，確保與 Zone A2 橫斷面不重疊（重疊時移到第 2 頁）。"""
    k, sh, pad = g.k, g.sh, g.pad
    sec_b = plan.block_of(BLOCK_SECTION)
    if sec_b is not None and sec_b.page == 0 and abs(sec_b.x - notes_blk.x) < 2.0 * k:
        if sec_b.y + sec_b.height > notes_blk.y - 0.5 * k:
            plan.page_count = max(plan.page_count, 2)
            sec_b.page = 1
            sec_b.x = round(2.2 * k, 2)
            sec_b.y = round(max(BASE_SEAL_Y1 * k + 0.6 * k, sh - pad - sec_b.height), 2)


def load_sheet_layout(folder: Path | str | None) -> SheetLayoutPlan | None:
    if not folder:
        return None
    path = Path(folder) / BASIC / SHEET_LAYOUT_FILE
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    return SheetLayoutPlan.from_dict(raw)


def save_sheet_layout(folder: Path | str, plan: SheetLayoutPlan) -> Path:
    path = Path(folder) / BASIC / SHEET_LAYOUT_FILE
    from .history import LAYOUT, versioned
    payload = plan.to_dict()
    with versioned(folder, LAYOUT, payload):
        return atomic_write_json(path, payload)


# ─────────────────────────────────────────────────────────────────────────────
# 圖面清單與逐頁配置（① 出圖數量 → ② 選擇插入圖面 → ③ 圖面排版 → ④ 確認配置）
# ─────────────────────────────────────────────────────────────────────────────
SPAN_KINDS = (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT)
REF_KINDS = SPAN_KINDS + PIER_KINDS + (BLOCK_SECTION_ABUT, BLOCK_ABUT_ELEV, BLOCK_LOCAL_DETAIL)
SINGLE_KINDS = (BLOCK_LOCATION, BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL, BLOCK_SECTION, BLOCK_SECTION_DETAIL, BLOCK_NOTES, BLOCK_QTY_TABLE)

_KIND_TITLES = {
    BLOCK_LOCATION: '位置圖',
    BLOCK_PLAN_UPPER: '上構平面',
    BLOCK_PLAN_LOWER: '下構平面',
    BLOCK_PLAN_UPPER_ALL: '全橋上構平面',
    BLOCK_PLAN_LOWER_ALL: '全橋下構平面',
    BLOCK_SECTION: '橫斷面',
    BLOCK_SECTION_ABUT: '橋台立面圖',
    BLOCK_ABUT_ELEV: '橋台側視圖',
    BLOCK_SECTION_DETAIL: '主梁、橋面板修復示意圖（橫斷面局部）',
    BLOCK_LOCAL_DETAIL: '局部斷面圖',
    BLOCK_QTY_TABLE: '維修數量統計表',
    BLOCK_PIER: '橋墩立面（正面）',
    BLOCK_PIER_BACK: '橋墩立面（背面）',
    BLOCK_PIER_LEFT: '橋墩側視（左側）',
    BLOCK_PIER_RIGHT: '橋墩側視（右側）',
    BLOCK_SIDE_LEFT: '左側視圖',
    BLOCK_SIDE_RIGHT: '右側視圖',
    BLOCK_NOTES: '說明',
}


@dataclass
class DrawingItem:
    """可插入出圖的一張圖面（圖面清單的一列）。"""

    key: str          # 唯一鍵＝區塊 id
    kind: str
    ref: int          # 跨號／墩號（不適用為 0）
    group: str        # 分組標題
    title: str        # 例「S2 下構平面」「P2 橋墩立面」「📷 照片名稱」
    photo_filename: str = ''
    out_group: str = ''   # 輸出分組（重複出圖）


GROUP_KINDS = (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_SECTION, *PIER_KINDS, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT)


def block_id_for(kind: str, ref: int = 0, group: str = '') -> str:
    """區塊 id：第 1 跨／P1 沿用舊 id（相容舊 sheet_layout.json），其餘加 _s{n}／_p{n}；輸出分組再加 __{分組}。"""
    base = _base_block_id(kind, ref)
    return f'{base}__{group}' if group else base


def _base_block_id(kind: str, ref: int = 0) -> str:
    r = max(1, int(ref or 1))
    if kind in SPAN_KINDS:
        return kind if r == 1 else f'{kind}_s{r}'
    if kind in PIER_KINDS:
        return kind if r == 1 else f'{kind}_p{r}'
    if kind in (BLOCK_SECTION_ABUT, BLOCK_ABUT_ELEV):
        return f'{kind}_a{r}'
    if kind == BLOCK_LOCAL_DETAIL:
        return f'{kind}_{r}'
    return kind


def drawing_title(kind: str, ref: int = 0, span_count: int = 1) -> str:
    base = _KIND_TITLES.get(kind, kind)
    r = max(1, int(ref or 1))
    if kind in SPAN_KINDS:
        return f'S{r}{base}' if span_count >= 2 else base
    if kind in PIER_KINDS:
        return f'P{r}{base}'
    if kind in (BLOCK_SECTION_ABUT, BLOCK_ABUT_ELEV):
        return f'A{r}{base}'
    if kind == BLOCK_LOCAL_DETAIL:
        return LOCAL_DETAIL_BY_REF.get(r, ('', base))[1]
    if kind == BLOCK_SECTION:
        return 'S1 橫斷面（不含橋台）'
    return base


def output_groups_of(annotations) -> list[tuple[str, int, str]]:
    """缺失標註中有設定「輸出分組」者 → [(圖面種類, 跨／墩號, 分組)]（供圖面清單列出重複出圖的項目）。

    主梁側面有缺失者（側視圖標註或平面圖的側面彎折）每根主梁各自成對列出左／右側視圖，不與橋跨側視圖混在一起。
    """
    out: list[tuple[str, int, str]] = []

    def add(*keys):
        out.extend(k for k in keys if k not in out)
    for a in annotations or []:
        code = str(getattr(a, 'component_code', '') or '').strip()
        if getattr(a, 'view', '') == VIEW_PLAN and is_girder_group(code) and max(a.wrap_left_m, a.wrap_right_m) > 0:
            add((BLOCK_SIDE_LEFT, max(1, int(a.span_index or 1)), code), (BLOCK_SIDE_RIGHT, max(1, int(a.span_index or 1)), code))
        g = str(getattr(a, 'output_group', '') or '').strip()
        kind = _VIEW_TO_BLOCK.get(getattr(a, 'view', ''))
        if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
            g = side_out_group(a)
        if not g or not kind:
            continue
        if getattr(a, 'view', '') == 'section' and g in ('A1', 'A2'):
            continue      # 橫斷面 A1／A2 由「A1／A2 橋台端橫斷面」圖面輸出
        ref = 0 if kind == BLOCK_SECTION else max(1, int(getattr(a, 'span_index', 1) or 1))
        keys = [(BLOCK_SIDE_LEFT, ref, g), (BLOCK_SIDE_RIGHT, ref, g)] if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT) else [(kind, ref, g)]
        add(*keys)
    return out


def group_drawing_title(kind: str, ref: int, group: str, span_count: int = 1) -> str:
    """輸出分組圖面的圖名（依個人出圖習慣，例「橋面板修復平面示意圖」「P1橋墩修復立面示意圖」）。"""
    s = f'S{max(1, ref)}' if span_count >= 2 and not is_girder_group(group) and group not in ABUT_GROUPS else ''      # 橋台 A1／A2 不分跨；主梁編號 3G2 已含跨號
    if kind == BLOCK_PLAN_LOWER:
        group = '、'.join(plan_group_parts(group)) or group            # 合併圖面：主梁、橫隔梁修復平面示意圖
        return f'{s}{group}修復平面示意圖'
    if kind == BLOCK_PLAN_UPPER:
        return f'{s}{group}修復平面示意圖(上構)'
    if kind == BLOCK_SECTION:
        return f'{group}修復示意圖(橫斷面)'
    if kind in PIER_SIDE_KINDS:
        return f'P{max(1, ref)}{group}修復側視示意圖({"左側" if kind == BLOCK_PIER_LEFT else "右側"})'
    if kind in PIER_KINDS:
        return f'P{max(1, ref)}{group}修復立面示意圖' + ('(背面)' if kind == BLOCK_PIER_BACK else '')
    if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
        side = '左' if kind == BLOCK_SIDE_LEFT else '右'
        if group == RAIL_INNER:            # 看左護欄內側時，圖面方向與右側視圖相同
            return f'{s}{"右" if kind == BLOCK_SIDE_LEFT else "左"}護欄內側視圖'
        return f'{s}{group}修復{side}側視示意圖'
    return group


def span_group_label(span_no: int, span_count: int) -> str:
    """圖面清單的橋跨分組：S1（A1、S1、P1）、S2（S2、P2）…末跨（Sn、A2）；單跨為 S1（A1、S1、A2）。"""
    parts = (['A1'] if span_no == 1 else []) + [f'S{span_no}', 'A2' if span_no >= span_count else f'P{span_no}']
    return f'S{span_no}（{"、".join(parts)}）'


def drawing_catalog(span_count: int = 1, photos: list[dict] | None = None,
                    groups: list[tuple[str, int, str]] | None = None,
                    local_details: dict[str, str] | None = None,
                    plan_parts=PLAN_PARTS[:3]) -> list[DrawingItem]:
    """可插入的圖面，依序：位置圖與照片 → 全橋平面 → 各跨 → 橫斷面 → 局部斷面圖 → 說明與統計。

    local_details＝本橋可出的局部斷面圖 {鍵: 圖名}，與製圖區「局部斷面圖」頁相同。

    各跨依「橋台立面、上／下構平面、橋墩立面、橋台側視、側視圖」排列；依輸出分組（output_groups_of）重複出圖者
    接在同一種圖面下方。plan_parts＝下構平面可單獨出圖的構件（annotations.plan_parts_for），另列出兩兩合併的圖面。
    """
    sc = max(1, int(span_count or 1))
    items: list[DrawingItem] = [DrawingItem(BLOCK_LOCATION, BLOCK_LOCATION, 0, '位置圖與照片', '位置圖')]
    for i, ph in enumerate(photos or []):
        fn = str(ph.get('filename') or f'photo_{i + 1}')
        cap = str(ph.get('caption') or Path(fn).stem)
        items.append(DrawingItem(f'photo_{i + 1}', BLOCK_PHOTO, 0, '位置圖與照片',
                                 f'📷 {cap if len(cap) <= 18 else cap[:17] + "…"}', photo_filename=fn))
    if sc >= 2:
        items.append(DrawingItem(BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_UPPER_ALL, 0, '全橋平面', f'全橋平面圖（S1～S{sc}）'))
        items.append(DrawingItem(BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_LOWER_ALL, 0, '全橋平面', f'全橋下構平面（S1～S{sc}）'))

    def add(grp: str, ref: int, *kinds: str):
        """同一組圖面（例左、右側視圖）連同其輸出分組重複圖面。"""
        for kind in kinds:
            items.append(DrawingItem(block_id_for(kind, ref), kind, ref, grp, drawing_title(kind, ref, sc)))
            if kind == BLOCK_PLAN_LOWER:
                for p in (*plan_parts, *plan_part_pairs(plan_parts)):
                    items.append(DrawingItem(block_id_for(kind, ref, p), kind, ref, grp,
                                             f'{drawing_title(kind, ref, sc)}（{p}）', out_group=p))
        if BLOCK_SIDE_LEFT in kinds:
            for kind in (BLOCK_SIDE_RIGHT, BLOCK_SIDE_LEFT):
                items.append(DrawingItem(block_id_for(kind, ref, RAIL_INNER), kind, ref, grp, group_drawing_title(kind, ref, RAIL_INNER, sc), out_group=RAIL_INNER))
        for kind, g_ref, g in groups or []:
            if kind in kinds and g_ref == ref and g != RAIL_INNER and not (kind == BLOCK_PLAN_LOWER and (g in plan_parts or plan_group_parts(g))):
                items.append(DrawingItem(block_id_for(kind, ref, g), kind, ref, grp,
                                         f'🔁 {group_drawing_title(kind, ref, g, sc)}', out_group=g))

    for s_no in range(1, sc + 1):
        grp = span_group_label(s_no, sc)
        ends = [n for n, at in ((1, 1), (2, sc)) if at == s_no]       # 本跨的橋台：首跨 A1、末跨 A2
        if 1 in ends:
            add(grp, 1, BLOCK_SECTION_ABUT)
        add(grp, s_no, BLOCK_PLAN_UPPER)
        add(grp, s_no, BLOCK_PLAN_LOWER)
        if s_no < sc:
            for face in PIER_KINDS:
                add(grp, s_no, face)
        if 2 in ends:
            add(grp, 2, BLOCK_SECTION_ABUT)
        for a_no in ends:
            add(grp, a_no, BLOCK_ABUT_ELEV)
        add(grp, s_no, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT)
    add('橫斷面', 0, BLOCK_SECTION)
    add('橫斷面', 0, BLOCK_SECTION_DETAIL)
    for r_no, d_key, d_lbl in LOCAL_DETAIL_SPECS:
        if d_key in (local_details or {}):
            items.append(DrawingItem(block_id_for(BLOCK_LOCAL_DETAIL, r_no), BLOCK_LOCAL_DETAIL, r_no, '局部斷面圖', local_details[d_key] or d_lbl))
    items.append(DrawingItem(BLOCK_NOTES, BLOCK_NOTES, 0, '說明與統計', '維修說明與通則'))
    items.append(DrawingItem(BLOCK_QTY_TABLE, BLOCK_QTY_TABLE, 0, '說明與統計', '維修數量統計表'))
    return items


def block_size_for(kind: str, *, k: float, full_width_m: float, span_length_m: float,
                   girder_height_m: float = 1.0, pier_height_m: float = 3.5,
                   clearance_m: float | None = None, callout_kinds=(), span_count: int = 1) -> tuple[float, float]:
    """各種圖面區塊的預設尺寸（與 build_default_layout 相同規則）。"""
    w, h = _block_size(kind, k=k, full_width_m=full_width_m, span_length_m=span_length_m,
                       girder_height_m=girder_height_m, pier_height_m=pier_height_m,
                       clearance_m=clearance_m, span_count=span_count)
    if kind in (callout_kinds or ()):
        w = round(w + CALLOUT_RESERVE_W_M * k, 2)
    return w, h


def _block_size(kind: str, *, k: float, full_width_m: float, span_length_m: float,
                girder_height_m: float = 1.0, pier_height_m: float = 3.5,
                clearance_m: float | None = None, span_count: int = 1) -> tuple[float, float]:
    fw = max(2.0, float(full_width_m or 8.5))
    sl = max(3.0, float(span_length_m or 15.0))
    gh = max(0.0, float(girder_height_m or 0.0))
    total_elev_h = max(2.2, gh + 1.6)
    if kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER):
        return round(fw + 3.6 * k, 2), round(sl + 5.8 * k, 2)
    if kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL):
        return round(fw + (3.6 + (FULL_LOWER_DIM_M if kind == BLOCK_PLAN_LOWER_ALL else 0.0)) * k, 2), round(sl * max(1, int(span_count or 1)) + 5.8 * k, 2)
    if kind == BLOCK_SECTION:
        return round(fw + 3.2 * k, 2), round(total_elev_h + 3.8 * k, 2)
    if kind == BLOCK_SECTION_ABUT:   # 橫斷面＋支承＋梁下淨高＋地面下截斷
        clr = float(clearance_m or pier_height_m or 3.0)
        return round(fw + 3.2 * k, 2), round(total_elev_h + clr + 0.9 + 3.8 * k, 2)
    if kind == BLOCK_ABUT_ELEV:   # 橋台縱向剖面：主梁一段＋橋台＋背填土，兩側尺寸
        clr = float(clearance_m or pier_height_m or 3.0)
        return (round((max(1.4, 0.35 * clr + 0.6) + 2.6) * DETAIL_MAG + 6.5 * k, 2),
                round((clr + 0.6 + gh + 0.4) * DETAIL_MAG + 4.6 * k, 2))
    if kind in PIER_SIDE_KINDS:     # 寬度為上限，實際依畫出的內容（_fit_note_blocks）
        return round(7.0 + 3.2 * k, 2), round(max(3.5, pier_height_m + 2.2) + gh + 0.4 + 3.6 * k, 2)
    if kind in PIER_KINDS:
        return round(fw + 3.2 * k, 2), round(max(3.5, pier_height_m + 2.2) + gh + 0.4 + 3.6 * k, 2)      # 含上部結構
    if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
        return round(sl + 3.4 * k, 2), round(max(3.2, total_elev_h + 1.2) + 3.8 * k, 2)
    if kind == BLOCK_LOCATION:
        return round(BASE_LOC_W_M * k, 2), round((BASE_LOC_H_M + 3.0) * k, 2)
    if kind == BLOCK_PHOTO:
        return round(BASE_PHOTO_W_M * k, 2), round((BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k, 2)
    if kind == BLOCK_NOTES:
        return round(22.0 * k, 2), round(8.0 * k, 2)
    if kind == BLOCK_SECTION_DETAIL:   # 局部斷面（放大 DETAIL_MAG 倍）＋尺寸＋註解
        return (round(max(min(fw, 2.6) * DETAIL_MAG + 4.0 * k, 12.6 * k), 2),      # 至少容得下圖名
                round((max(0.5, gh) + 1.3) * DETAIL_MAG + 6.8 * k, 2))
    if kind == BLOCK_LOCAL_DETAIL:     # 局部斷面圖（N.T.S.，依框自動取倍率）
        return round(11.0 * k, 2), round(9.6 * k, 2)
    if kind == BLOCK_QTY_TABLE:        # 維修數量統計表圖
        return round(QTY_TABLE_W * k, 2), round(9.5 * k, 2)
    return round(10.0 * k, 2), round(8.0 * k, 2)


def _block_label(item: DrawingItem, w: float, h: float) -> str:
    icons = {BLOCK_LOCATION: '📍', BLOCK_PLAN_UPPER: '🛣', BLOCK_PLAN_LOWER: '🗺',
             BLOCK_PLAN_UPPER_ALL: '🛣', BLOCK_PLAN_LOWER_ALL: '🗺', BLOCK_SECTION: '📐',
             BLOCK_SECTION_ABUT: '🏗', BLOCK_ABUT_ELEV: '🧱', BLOCK_SECTION_DETAIL: '🔍',
             BLOCK_LOCAL_DETAIL: '🔍', BLOCK_QTY_TABLE: '📊',
             **{kd: '🏛' for kd in PIER_KINDS}, BLOCK_SIDE_LEFT: '📏', BLOCK_SIDE_RIGHT: '📏', BLOCK_NOTES: '📝'}
    if item.kind == BLOCK_PHOTO:
        return item.title
    return f'{icons.get(item.kind, "")} {item.title}'.strip()


def find_block(plan: SheetLayoutPlan, kind: str, ref: int = 0, group: str = '') -> LayoutBlock | None:
    """依種類＋跨號／墩號（＋輸出分組）找區塊（ref 0 與 1 視為同一個）。"""
    want = max(1, int(ref or 1))
    for b in plan.blocks:
        if b.kind == kind and (kind not in REF_KINDS or b.ref_no == want) and b.group == (group or ''):
            return b
    return None


def _free_spot(plan: SheetLayoutPlan, page: int, w: float, h: float, ignore_id: str = '') -> tuple[float, float]:
    """在指定頁的黃色內框中，由左上往右下找第一個不重疊的位置（找不到則放左上）。"""
    x0, y0, x1, y1 = plan.draw_rect
    gap = 0.8 * plan.k
    step = 0.5 * plan.k
    others = [b for b in plan.blocks_on_page(page) if b.id != ignore_id]

    def clash(x: float, y: float) -> bool:
        for o in others:
            ow, oh = o.effective_size()
            if x < o.x + ow + gap and x + w + gap > o.x and y < o.y + oh + gap and y + h + gap > o.y:
                return True
        return False

    y = y1 - gap - h
    while y >= y0 + gap - 1e-6:
        x = x0 + gap
        while x + w <= x1 - gap + 1e-6:
            if not clash(x, y):
                return round(x, 2), round(y, 2)
            x += step
        y -= step
    return round(x0 + gap, 2), round(max(y0, y1 - gap - h), 2)


def default_scale_y(kind: str, height: float, k: float) -> float:
    """剛插入時的長度倍率：全橋平面圖太長時縮到圖框放得下。"""
    if kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL) and height > 45.0 * k:
        return round(max(0.05, min(1.0, (42.0 * k) / max(1.0, height))), 2)
    return 1.0


def place_drawing(plan: SheetLayoutPlan, item: DrawingItem, page: int, *, context: dict | None = None,
                  rotation: int | None = None) -> LayoutBlock:
    """② 將圖面插入指定圖頁：已存在則移到該頁並顯示，否則依預設尺寸建立並找空位擺放。

    rotation：由清單新插入時的方向（製圖區目前的直式／橫式）；已在圖頁上者維持使用者旋轉過的方向。
    """
    ctx = dict(context or {})
    page = max(0, int(page))
    plan.page_count = max(plan.page_count, page + 1)
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    w, h = block_size_for(
        item.kind, k=plan.k, full_width_m=ctx.get('full_width_m', 8.5), span_length_m=ctx.get('span_length_m', 15.0),
        girder_height_m=ctx.get('girder_height_m', 1.0), pier_height_m=ctx.get('pier_height_m', 3.5),
        clearance_m=ctx.get('clearance_m'), callout_kinds=ctx.get('callout_kinds') or (),
        span_count=ctx.get('span_count', 1),
    )
    if blk is not None:
        moved = blk.page != page or not blk.visible
        if rotation is not None and not blk.visible and blk.kind in ROTATABLE_KINDS:
            blk.rotation = rotation
        if not blk.visible:                     # 建立時還沒有缺失的圖塊，補上引線說明的預留寬度
            blk.fit = blk.fit_top = None
            if item.kind in (ctx.get('callout_kinds') or ()):
                blk.width = max(blk.width, w)
        blk.page = page
        blk.visible = True
        if moved:
            blk.x, blk.y = _free_spot(plan, page, *blk.effective_size(), ignore_id=blk.id)
        unconfirm_page(plan, page)
        return blk
    init_sy = default_scale_y(item.kind, h, plan.k)
    rot = int(rotation or 0) if item.kind in ROTATABLE_KINDS else 0
    size = (round(w, 2), round(h * init_sy, 2))
    x, y = _free_spot(plan, page, *(size[::-1] if rot % 180 == 90 else size))
    blk = LayoutBlock(id=item.key, kind=item.kind, label=_block_label(item, w, h), page=page, x=x, y=y,
                      width=w, height=h, visible=True, photo_filename=item.photo_filename,
                      ref=item.ref if item.kind in REF_KINDS else 0, group=item.out_group,
                      scale_y=init_sy, rotation=rot)
    plan.blocks.append(blk)
    unconfirm_page(plan, page)
    return blk


def place_drawings(plan: SheetLayoutPlan, items: list[DrawingItem], page: int, *, context: dict | None = None, rotation_of=None) -> list[int]:
    """依序插入多張圖面：先放指定圖頁，放不下（會壓到其他圖面）時接著放到新增的圖頁。回傳新增的頁索引。"""
    pages, added = [page], []

    def crowded(blk: LayoutBlock) -> bool:
        w, h = blk.effective_size()
        return any(blk.x < o.x + ow and blk.x + w > o.x and blk.y < o.y + oh and blk.y + h > o.y
                   for o in plan.blocks_on_page(blk.page) if o is not blk for ow, oh in (o.effective_size(),))

    for item in items:
        rot = rotation_of(item) if rotation_of else None
        for p in pages:
            if not crowded(place_drawing(plan, item, p, context=context, rotation=rot)):
                break
        else:
            added.append(add_sheet_page(plan))
            pages.append(added[-1])
            place_drawing(plan, item, added[-1], context=context, rotation=rot)
    return added


def remove_drawing(plan: SheetLayoutPlan, item: DrawingItem) -> bool:
    """② 從圖頁取消插入（區塊保留位置但不出圖）。"""
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    if blk is None or not blk.visible:
        return False
    blk.visible = False
    unconfirm_page(plan, blk.page)
    return True


def item_placement(plan: SheetLayoutPlan, item: DrawingItem) -> int | None:
    """回傳圖面目前插入的圖頁（未插入回傳 None）。"""
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    return blk.page if (blk is not None and blk.visible) else None


def add_sheet_page(plan: SheetLayoutPlan) -> int:
    """① 新增一張圖頁（S-1a、S-1b…），回傳新頁索引。"""
    plan.page_count += 1
    return plan.page_count - 1


def remove_sheet_page(plan: SheetLayoutPlan, page: int) -> bool:
    """① 刪除圖頁：該頁圖面改為不出圖，後面圖頁往前遞補（至少保留 1 頁）。"""
    page = int(page)
    if plan.page_count <= 1 or not (0 <= page < plan.page_count):
        return False
    for b in plan.blocks:
        if b.page == page:
            b.visible = False
            b.page = 0 if page > 0 else 0
        elif b.page > page:
            b.page -= 1
    plan.confirmed_pages = sorted({(p - 1 if p > page else p) for p in plan.confirmed_pages if p != page})
    plan.page_count -= 1
    return True


def unconfirm_page(plan: SheetLayoutPlan, page: int):
    if page in plan.confirmed_pages:
        plan.confirmed_pages = [p for p in plan.confirmed_pages if p != page]


def page_issues(plan: SheetLayoutPlan, page: int) -> list[str]:
    tag = page_code(page)
    return [s for s in plan.check_issues() if s.startswith(tag + '「')]


def confirm_page(plan: SheetLayoutPlan, page: int) -> list[str]:
    """④ 確認圖頁配置：無超框／重疊才標為已確認，回傳問題清單（空＝已確認）。"""
    issues = page_issues(plan, page)
    if not plan.blocks_on_page(page):
        issues = [f'{page_code(page)} 尚未插入任何圖面']
    if not issues and page not in plan.confirmed_pages:
        plan.confirmed_pages = sorted(set(plan.confirmed_pages) | {int(page)})
    return issues


def align_plan_and_side(
    plan: 'SheetLayoutPlan',
    *,
    plan_kind: str = BLOCK_PLAN_LOWER,
    side_kind: str = BLOCK_SIDE_LEFT,
    ref: int = 1,
) -> bool:
    """一鍵將平面圖轉為水平並與側視圖同頁上下嚴格對齊（匯出 CAD 自動加上 A1/A2 跨視圖虛線投影線）。
    - 左側視圖 (A1→A2)：平面圖轉 90°
    - 右側視圖 (A2→A1)：平面圖轉 270°
    """
    p_blk = find_block(plan, plan_kind, ref) or plan.block_of(plan_kind) or plan.block_of(BLOCK_PLAN_LOWER) or plan.block_of(BLOCK_PLAN_UPPER)
    s_blk = find_block(plan, side_kind, ref) or plan.block_of(side_kind) or plan.block_of(BLOCK_SIDE_LEFT) or plan.block_of(BLOCK_SIDE_RIGHT)
    if p_blk is None or s_blk is None:
        return False

    k = plan.k
    p_blk.rotation = 270 if s_blk.kind == BLOCK_SIDE_RIGHT else 90
    p_blk.visible = True
    s_blk.visible = True
    s_blk.page = p_blk.page

    x0, y0, x1, y1 = plan.draw_rect
    sx0, _, _, sy1 = plan.pe_seal_rect
    pw, ph = p_blk.effective_size()
    sw, sh = s_blk.effective_size()
    gap = round(1.8 * k, 2)
    max_w = max(pw, sw)

    ax = x0 if max_w >= (x1 - x0) else min(max(p_blk.x, x0 + 0.8 * k), x1 - max_w)
    ax = round(ax, 2)
    min_y = (sy1 + 0.4 * k) if (ax + max_w > sx0 - 0.3 * k) else (y0 + 0.8 * k)

    if p_blk.y >= min_y + sh + gap and p_blk.y + ph <= y1:
        plan_y = round(p_blk.y, 2)
        side_y = round(plan_y - gap - sh, 2)
    else:
        side_y = round(min_y, 2)
        plan_y = round(min(y1 - ph, side_y + sh + gap), 2)
        if plan_y < side_y + sh + 0.4 * k:
            side_y = round(max(y0, plan_y - gap - sh), 2)

    p_blk.x, p_blk.y = plan.clamp_into_frame(p_blk, ax, plan_y)
    s_blk.x, s_blk.y = plan.clamp_into_frame(s_blk, p_blk.x, side_y)
    unconfirm_page(plan, p_blk.page)
    return True


def apply_leader_standard_layout(plan: 'SheetLayoutPlan', annotation_count: int = 0) -> 'SheetLayoutPlan':
    """套用核可之「100% 傳統正交拉線標準骨架」：
    - 左上 Zone A 位置圖 ＋ 正下方固定 Zone A2 說明欄（北港 1130 風格，徹底解放右下角）
    - 右上 Zone B 照片固定 2×3 上限 6 張，第 7 張起進續頁頂部單列 4 張（嚴禁 L 形）
    - 下中 Zone C 水平平面圖 (90°) 並預留右側引線走廊（自動避讓右下角技師圖記）
    - 若啟用側視圖，自動與平面圖同頁上下對齊以輸出 A1/A2 跨視圖虛線投影
    """
    k = plan.k
    sh = plan.sheet_height_m
    x0, y0, x1, y1 = plan.draw_rect
    _, _, _, seal_y1 = plan.pe_seal_rect

    loc = plan.block_of(BLOCK_LOCATION)
    loc_x = round(1.20 * k, 2)
    loc_y = round(sh - 1.25 * k - (loc.height if loc else (BASE_LOC_H_M + 3.0) * k), 2)
    if loc is not None:
        loc.page = 0
        loc.x, loc.y = plan.clamp_into_frame(loc, loc_x, loc_y)
        loc_y = loc.y

    notes = plan.block_of(BLOCK_NOTES)
    if notes is not None:
        notes.page = 0
        notes.width = round(BASE_LOC_W_M * k, 2)
        notes.x = loc_x
        notes.y = round(max(y0 + 0.5 * k, loc_y - 1.0 * k - notes.height), 2)
        fit_notes_block(plan, annotation_count)

    photos = [b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.visible]
    p0_photo_min_y = loc_y
    p1_has_photos = False
    for idx, ph in enumerate(photos):
        if idx < 6:
            px, py, _, _ = _default_photo_slot(idx, k, sh, continuation=False)
            ph.page = 0
            ph.x, ph.y = plan.clamp_into_frame(ph, px, py)
            p0_photo_min_y = min(p0_photo_min_y, ph.y)
        else:
            sub = idx - 6
            ph.page = 1 + sub // 4
            plan.page_count = max(plan.page_count, ph.page + 1)
            px, py, _, _ = _default_photo_slot(sub % 4, k, sh, continuation=True)
            ph.x, ph.y = plan.clamp_into_frame(ph, px, py)
            if ph.page == 1:
                p1_has_photos = True

    p0_top = (p0_photo_min_y if photos else (y1 - 0.5 * k)) - 1.2 * k
    p1_top = (sh - 1.25 * k - (BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k - 1.2 * k) if p1_has_photos else (y1 - 1.0 * k)
    zone_c_x = round(24.6 * k, 2)

    up = plan.block_of(BLOCK_PLAN_UPPER)
    lo = plan.block_of(BLOCK_PLAN_LOWER)
    sl = plan.block_of(BLOCK_SIDE_LEFT)
    sr = plan.block_of(BLOCK_SIDE_RIGHT)
    active_side = sr if (sr and sr.visible and not (sl and sl.visible)) else (sl if (sl and sl.visible) else None)

    cur_p0_top = p0_top
    for blk in (up, lo):
        if blk is None or not blk.visible:
            continue
        blk.rotation = 270 if (blk is lo and active_side is sr and active_side is not None) else 90
        bw, bh = blk.effective_size()
        fits_p0 = (zone_c_x + bw <= x1 - 0.5 * k) and (cur_p0_top - bh >= y0 + 0.8 * k)
        if fits_p0 and not (blk is lo and active_side is not None and (cur_p0_top - bh - active_side.effective_size()[1] - 1.8 * k < y0 + 0.5 * k)):
            blk.page = 0
            blk.x, blk.y = plan.clamp_into_frame(blk, zone_c_x, cur_p0_top - bh)
            if plan.block_hits_seal(blk):
                blk.y = round(max(y0, seal_y1 + 0.4 * k), 2)
            cur_p0_top = blk.y - 1.4 * k
        else:
            plan.page_count = max(plan.page_count, 2)
            blk.page = 1
            blk.x, blk.y = plan.clamp_into_frame(blk, round(2.2 * k, 2), max(y0 + 1.0 * k, p1_top - bh))

    if active_side is not None:
        target_plan_kind = BLOCK_PLAN_LOWER if (lo and lo.visible) else BLOCK_PLAN_UPPER
        align_plan_and_side(plan, plan_kind=target_plan_kind, side_kind=active_side.kind, ref=active_side.ref_no)

    sec = plan.block_of(BLOCK_SECTION)
    if sec is not None and sec.visible:
        notes_bot = notes.y if notes else loc_y
        sw_s, sh_s = sec.effective_size()
        if sw_s <= BASE_LOC_W_M * k + 1.0 * k and notes_bot - (y0 + 1.4 * k) >= sh_s + 0.6 * k:
            sec.page = 0
            sec.x, sec.y = plan.clamp_into_frame(sec, loc_x, y0 + 1.4 * k)
        else:
            plan.page_count = max(plan.page_count, 2)
            sec.page = 1
            sec.x, sec.y = plan.clamp_into_frame(sec, round(40.0 * k, 2), max(seal_y1 + 0.8 * k, p1_top - sh_s))

    plan.confirmed_pages = []
    return plan


def auto_arrange_page(plan: SheetLayoutPlan, page: int) -> bool:
    """③ 本頁自動排版：位置圖放左上、說明固定於位置圖正下方（無位置圖則放左下）、照片頂部整齊排、圖面避開右下技師圖記。"""
    blocks = plan.blocks_on_page(page)
    if not blocks:
        return False
    k = plan.k
    x0, y0, x1, y1 = plan.draw_rect
    sx0, _, _, sy1 = plan.pe_seal_rect
    gap = 1.0 * k

    loc = next((b for b in blocks if b.kind == BLOCK_LOCATION), None)
    notes = [b for b in blocks if b.kind == BLOCK_NOTES]
    photos = [b for b in blocks if b.kind == BLOCK_PHOTO]
    rest = [b for b in blocks if b.kind not in (BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO)]

    left_col_x = round(1.20 * k, 2)
    sh = plan.sheet_height_m
    top_anchor_y = sh - 1.25 * k
    right_start_x = round(24.6 * k, 2) if loc is not None else left_col_x

    if loc is not None:
        lw, lh = loc.effective_size()
        loc.x, loc.y = plan.clamp_into_frame(loc, left_col_x, round(top_anchor_y - lh, 2))
        note_top = loc.y - 0.9 * k
        for nb in notes:
            nw, nh = nb.effective_size()
            nb.width = round(min(nb.width, lw), 2) if nb.width > lw + 1.0 * k else nb.width
            nb.x, nb.y = plan.clamp_into_frame(nb, left_col_x, max(y0 + gap, note_top - nh))
            note_top = nb.y - 0.9 * k
    else:
        for nb in notes:
            nw, nh = nb.effective_size()
            nb.x, nb.y = plan.clamp_into_frame(nb, left_col_x, y0 + gap)

    # 照片一律套用與首頁／預設排版相同的固定網格（確保每一頁位置圖與照片座標 100% 一致）
    photo_min_y = top_anchor_y
    is_cont = loc is None
    for idx, pb in enumerate(photos):
        px, py, pw_slot, ph_slot = _default_photo_slot(
            idx, k, sh, continuation=is_cont, total_on_page=len(photos),
        )
        pb.width = pw_slot
        pb.height = ph_slot
        pb.x, pb.y = plan.clamp_into_frame(pb, px, py)
        photo_min_y = min(photo_min_y, pb.y)

    # 其餘工程圖面排在照片下方，自動避讓右下角技師執業圖記
    rest.sort(key=lambda b: -b.effective_size()[1])
    cur_x = right_start_x if (loc is not None and not photos) else (right_start_x if loc is not None else left_col_x)
    cur_top = (photo_min_y - gap) if photos else (y1 - gap)
    row_h = 0.0
    for b in rest:
        w, h = b.effective_size()
        if cur_x + w > x1 - gap + 1e-6 and cur_x > (right_start_x if loc is not None else left_col_x):
            cur_x = right_start_x if loc is not None else left_col_x
            cur_top -= row_h + gap
            row_h = 0.0
        cand_y = max(y0 + gap, cur_top - h) if h < y1 - y0 else y0
        if cur_x + w > sx0 - 0.2 * k and cand_y < sy1 + 0.3 * k:
            cand_y = min(y1 - h, sy1 + 0.4 * k)
        b.x, b.y = plan.clamp_into_frame(b, cur_x, cand_y)
        cur_x += w + gap
        row_h = max(row_h, h)

    unconfirm_page(plan, page)
    return True


def rearrange_page_photos(plan: SheetLayoutPlan, page: int) -> bool:
    """只重排指定圖頁的照片區塊（依預設照片網格由左而右、由上而下整齊排列，不動該頁其他工程圖面與位置圖）。"""
    blocks = plan.blocks_on_page(page)
    photos = [b for b in blocks if b.kind == BLOCK_PHOTO]
    if not photos:
        return False
    loc = next((b for b in blocks if b.kind == BLOCK_LOCATION), None)
    k = plan.k
    sh = plan.sheet_height_m
    is_cont = loc is None
    def _photo_sort_key(b: LayoutBlock):
        tail = str(b.id or '').rsplit('_', 1)[-1]
        return (int(tail) if tail.isdigit() else 99999, str(b.photo_filename or ''), str(b.id or ''))

    photos.sort(key=_photo_sort_key)
    for idx, pb in enumerate(photos):
        px, py, pw_slot, ph_slot = _default_photo_slot(
            idx, k, sh, continuation=is_cont, total_on_page=len(photos),
        )
        pb.width = pw_slot
        pb.height = ph_slot
        pb.x, pb.y = plan.clamp_into_frame(pb, px, py)
    unconfirm_page(plan, page)
    return True


def swap_adjacent_photo(plan: SheetLayoutPlan, block_id: str, direction: str) -> str | None:
    """將指定照片圖塊與同頁「上／下／左／右」最近相鄰照片互換位置（交換 x, y, width, height）。

    direction: 'up' | 'down' | 'left' | 'right'（CAD 模型空間：+Y 向上、+X 向右）。
    回傳被互換對象的 block_id；若該方向無相鄰照片則回傳 None。
    """
    d = str(direction or '').strip().lower()
    if d not in ('up', 'down', 'left', 'right'):
        return None
    blk = next((b for b in plan.blocks if b.id == block_id and b.kind == BLOCK_PHOTO and b.visible), None)
    if blk is None:
        return None
    peers = [b for b in plan.blocks_on_page(blk.page) if b.kind == BLOCK_PHOTO and b.id != blk.id]
    if not peers:
        return None
    cx = blk.x + blk.width / 2.0
    cy = blk.y + blk.height / 2.0
    best: LayoutBlock | None = None
    best_score = float('inf')
    eps = 0.08 * plan.k
    for other in peers:
        ox = other.x + other.width / 2.0
        oy = other.y + other.height / 2.0
        dx = ox - cx
        dy = oy - cy
        if d == 'left' and dx < -eps:
            score = abs(dx) + 2.5 * abs(dy)
        elif d == 'right' and dx > eps:
            score = abs(dx) + 2.5 * abs(dy)
        elif d == 'up' and dy > eps:
            score = abs(dy) + 2.5 * abs(dx)
        elif d == 'down' and dy < -eps:
            score = abs(dy) + 2.5 * abs(dx)
        else:
            continue
        if score < best_score:
            best_score = score
            best = other
    if best is None:
        return None
    blk.x, best.x = best.x, blk.x
    blk.y, best.y = best.y, blk.y
    blk.width, best.width = best.width, blk.width
    blk.height, best.height = best.height, blk.height
    unconfirm_page(plan, blk.page)
    return best.id
