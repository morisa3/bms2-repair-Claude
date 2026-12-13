"""出圖排版預覽與多頁圖框模型（鎖定 乾淨圖框.dxf / S-1~S-6(斗六).dxf 實測圖框 79.4×55.4 @ 1:100；零 Qt 依賴）。

實測基準（來自 乾淨圖框.dxf Paper Space S-1 視埠與模型空間紅框）：
- 1:100 單頁模型空間有效圖框：79.4 × 55.4（底部標題欄 5.5，多頁垂直間距 60.4）
- 位置圖紅框：21.17 × 15.88（左上角）
- 單張照片紅框：15.00 × 11.25（3 欄排列，水平間距 1.00，垂直列距 13.37；幾張照片就產生幾個獨立可拖曳框）
- 支援平面圖分成「上構（路面＋橋護欄）」與「下構（主梁＋隔梁）」、左側視圖／右側視圖、平面圖 0°/90°/180°/270° 旋轉、
  以及每個圖面獨立勾選是否插入出圖。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .folders import BASIC, atomic_write_json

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

DEFAULT_GENERAL_NOTE = (
    '說明:\n'
    '  1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。\n'
    '  2.本工程構造物打除、土石挖方及回填方經工地工程司核對後，以開挖機工時數量計價。\n'
    '  3.除另有註明外，平面及斷面尺寸單位為cm，高程及里程為m。'
)
NOTE_TEXT_H = 0.55          # 通則說明字高（1:100）
CALLOUT_TEXT_H = 0.45       # 鋼筋外露明細字高（1:100）
MTEXT_LINE_FACTOR = 1.67    # MTEXT 預設行距約為字高 1.67 倍
NOTES_MIN_W = 12.0

BLOCK_LOCATION = 'location'
BLOCK_PHOTO = 'photo'
BLOCK_PHOTOS = 'photos'           # 舊版單一照片群組（載入舊 json 向後相容）
BLOCK_SECTION = 'section'
BLOCK_PLAN_UPPER = 'plan_upper'   # 橋面平面圖（上構：路面＋護欄）
BLOCK_PLAN_LOWER = 'plan_lower'   # 橋面板平面圖（下構：主梁＋橫隔梁）
BLOCK_PLAN = BLOCK_PLAN_LOWER     # 向後相容別名
BLOCK_PIER = 'pier'
BLOCK_SIDE_LEFT = 'side_left'     # 左側視圖（上／下構）
BLOCK_SIDE_RIGHT = 'side_right'   # 右側視圖（上／下構）
BLOCK_NOTES = 'notes'

ROTATABLE_KINDS = (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER)


def page_code(page_index: int, sheet_no: int = 1) -> str:
    """0 → 'S-1'，1 → 'S-1a'，2 → 'S-1b'…（sheet_no 為圖框欄位：S-2、S-2a…）"""
    n = max(1, int(sheet_no or 1))
    if page_index <= 0:
        return f'S-{n}'
    suffix = chr(ord('a') + min(25, page_index - 1))
    return f'S-{n}{suffix}'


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

    def effective_size(self) -> tuple[float, float]:
        """旋轉 90° 或 270° 時，外接框寬高互換。"""
        if int(self.rotation) % 180 == 90:
            return self.height, self.width
        return self.width, self.height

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
        return d

    @classmethod
    def from_dict(cls, raw: dict) -> 'LayoutBlock':
        kind = str(raw.get('kind') or BLOCK_NOTES)
        if kind == 'plan':
            kind = BLOCK_PLAN_LOWER
        rot = int(raw.get('rotation') or 0) % 360
        if rot not in VALID_ROTATIONS:
            rot = 0
        return cls(
            id=str(raw.get('id') or 'block'),
            kind=kind,
            label=str(raw.get('label') or ''),
            page=max(0, int(raw.get('page') or 0)),
            x=round(float(raw.get('x') or 0.0), 2),
            y=round(float(raw.get('y') or 0.0), 2),
            width=max(1.0, round(float(raw.get('width') or 10.0), 2)),
            height=max(1.0, round(float(raw.get('height') or 8.0), 2)),
            visible=bool(raw.get('visible', True)),
            rotation=rot,
            photo_filename=str(raw.get('photo_filename') or ''),
        )


@dataclass
class SheetLayoutPlan:
    """整座橋的多頁出圖排版計畫。"""

    scale: int = 100
    page_count: int = 1
    blocks: list[LayoutBlock] = field(default_factory=list)
    notes_text: str = ''          # 使用者自訂通則說明（空白＝使用標準說明）

    @property
    def general_note(self) -> str:
        return self.notes_text.strip('\n') if self.notes_text.strip() else DEFAULT_GENERAL_NOTE

    @property
    def draw_rect(self) -> tuple[float, float, float, float]:
        """黃色內框（可繪圖範圍）(x0, y0, x1, y1)，相對頁面左下角。"""
        k = self.k
        return (round(BASE_DRAW_X0 * k, 3), round(BASE_DRAW_Y0 * k, 3),
                round(BASE_DRAW_X1 * k, 3), round(BASE_DRAW_Y1 * k, 3))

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
        return next((b for b in self.blocks if b.kind == kind), None)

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
            'scale': int(self.scale),
            'page_count': int(self.page_count),
            'sheet_width_m': self.sheet_width_m,
            'sheet_height_m': self.sheet_height_m,
            'blocks': [b.to_dict() for b in self.blocks],
            'notes_text': self.notes_text,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'SheetLayoutPlan':
        sc = int(raw.get('scale') or 100)
        if sc not in VALID_SCALES:
            sc = 100
        blocks = [LayoutBlock.from_dict(x) for x in (raw.get('blocks') or []) if isinstance(x, dict)]
        max_p = max((b.page for b in blocks), default=0)
        pc = max(1, int(raw.get('page_count') or 1), max_p + 1)
        return cls(scale=sc, page_count=pc, blocks=blocks, notes_text=str(raw.get('notes_text') or ''))


def _char_w(ch: str) -> float:
    """標楷體字寬（相對字高）：全形／中文 1.0，半形約 0.55，空白 0.5。"""
    if ch == ' ':
        return 0.5
    return 1.0 if ord(ch) > 0x2E7F or '\uff00' <= ch <= '\uffef' else 0.55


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


def notes_required_height(plan: 'SheetLayoutPlan', width: float, annotation_count: int = 0) -> float:
    """說明區塊依文字長度所需的高度（與 cad_export 的排版規則一致）。"""
    k = plan.k
    h = 0.5 * k
    if annotation_count:
        h += 1.0 * k + 4.2 * k * annotation_count
    h += 0.8 * k + mtext_height(plan.general_note, NOTE_TEXT_H * k, width) + 0.4 * k
    return round(h, 2)


def fit_notes_block(plan: 'SheetLayoutPlan', annotation_count: int = 0) -> bool:
    """依說明文字長度自動調整說明區塊高度（寬度保留使用者設定），保持下緣位置往上長並鎖在黃色內框內。"""
    blk = plan.block_of(BLOCK_NOTES)
    if blk is None:
        return False
    k = plan.k
    blk.width = round(max(NOTES_MIN_W * k, blk.width), 2)
    need = notes_required_height(plan, blk.width, annotation_count)
    if abs(need - blk.height) < 0.01:
        return False
    blk.height = need
    _, y0, _, y1 = plan.draw_rect
    blk.y = round(max(y0, min(blk.y, y1 - need)), 2)   # 保持下緣、往上長；頂到黃框才整體下移
    return True


def _default_photo_slot(idx: int, k: float, sh: float) -> tuple[float, float, float, float]:
    """依 乾淨圖框.dxf S-1 實測紅框位置（3 欄排列，每框 15.0×11.25 + 標題 1.65）計算第 idx 張照片格位。"""
    pw = round(BASE_PHOTO_W_M * k, 2)
    ph = round((BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k, 2)
    col = idx % 3
    row = idx // 3
    x0 = round((29.03 + col * (BASE_PHOTO_W_M + BASE_PHOTO_GAP_X_M)) * k, 2)
    # 第 0 列頂端距圖框上緣約 1.25*k（與 乾淨圖框.dxf y1=114.08 / 115.33 一致）
    top_y = sh - 1.25 * k - row * (BASE_PHOTO_PITCH_Y_M * k)
    y0 = round(top_y - ph, 2)
    return x0, y0, pw, ph


def sync_photo_blocks(plan: SheetLayoutPlan, photos: list[dict]) -> bool:
    """當 05.otherPic 照片新增、刪除或更名時，即時同步排版中的獨立照片區塊（保留已拖曳位置）。"""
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
            blk.photo_filename = fn
            blk.label = lbl
            new_photo_blocks.append(blk)
        else:
            px, py, pw, ph_h = _default_photo_slot(idx, k, sh)
            page = 0 if py >= plan.title_bar_h_m + 0.5 * k else 1
            if page >= 1:
                plan.page_count = max(plan.page_count, page + 1)
                sub_idx = idx - 6
                _, py2, _, _ = _default_photo_slot(max(0, sub_idx), k, sh)
                py = max(plan.title_bar_h_m + 1.5 * k, py2)
            new_photo_blocks.append(LayoutBlock(
                id=f'photo_{idx + 1}',
                kind=BLOCK_PHOTO,
                label=lbl,
                page=page,
                x=px,
                y=py,
                width=pw,
                height=ph_h,
                visible=True,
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

    sec_w = round(fw + 3.0 * k, 2)
    sec_h = round(total_elev_h + 2.4 * k, 2)
    plan_w = round(fw + 3.0 * k, 2)
    plan_h = round(sl + 3.0 * k, 2)
    pier_w = round(fw + 3.0 * k, 2)
    pier_h = round(max(3.5, pier_height_m + 2.2) + 2.2 * k, 2)
    side_w = round(sl + 3.0 * k, 2)
    side_h = round(max(3.2, total_elev_h + 1.2) + 2.4 * k, 2)

    # 1. 位置圖（依 乾淨圖框.dxf 實測 21.17 × 15.88 + 底部標題與座標 2.4）
    loc_w = round(BASE_LOC_W_M * k, 2)
    loc_h = round((BASE_LOC_H_M + 2.4) * k, 2)
    loc_x = round(3.60 * k, 2)
    loc_y = round(sh - 1.25 * k - loc_h, 2)

    blocks: list[LayoutBlock] = [
        LayoutBlock(
            id='location', kind=BLOCK_LOCATION, label='📍 橋梁位置圖＋座標＋指北針',
            page=0, x=loc_x, y=loc_y, width=loc_w, height=loc_h, visible=True,
        )
    ]

    # 2. 獨立照片區塊（幾張照片就生幾個可拖曳紅框，尺寸依 乾淨圖框.dxf 15.00 × 11.25）
    photo_list = list(photos) if photos is not None else [
        {'filename': f'photo_{i + 1}.jpg', 'caption': f'現場照片({i + 1})'} for i in range(max(0, int(photo_count or 0)))
    ]
    page_count = 1
    photo_min_y = loc_y
    for idx, ph in enumerate(photo_list):
        fn = str(ph.get('filename') or f'photo_{idx + 1}.jpg')
        cap = str(ph.get('caption') or Path(fn).stem)
        short_cap = cap if len(cap) <= 18 else (cap[:17] + '…')
        px, py, pw, ph_h = _default_photo_slot(idx, k, sh)
        if py >= tbh + 1.0 * k and idx < 6:
            p_page = 0
            photo_min_y = min(photo_min_y, py)
        else:
            p_page = 1
            page_count = max(page_count, 2)
            sub_idx = max(0, idx - 6)
            px, py, pw, ph_h = _default_photo_slot(sub_idx, k, sh)
        blocks.append(LayoutBlock(
            id=f'photo_{idx + 1}', kind=BLOCK_PHOTO, label=f'📷 {short_cap}',
            page=p_page, x=px, y=py, width=pw, height=ph_h, visible=True,
            photo_filename=fn,
        ))

    # 3. 剩餘下方空間評估
    top_used_y = min(loc_y, photo_min_y) - 1.4 * k
    avail_bot_h = max(0.0, top_used_y - (tbh + 1.2 * k))

    # 3a. 橋面平面圖（上構：路面＋護欄）
    up_fits_p0 = (plan_h <= avail_bot_h and 3.6 * k + plan_w <= sw - pad)
    if up_fits_p0:
        up_page, up_x, up_y = 0, round(3.6 * k, 2), round(tbh + 1.2 * k, 2)
    else:
        page_count = max(page_count, 2)
        up_page, up_x, up_y = 1, round(3.6 * k, 2), round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_upper', kind=BLOCK_PLAN_UPPER,
        label=f'🛣 橋面平面圖(上構：路面＋護欄) ({fw:.1f}×{sl:.1f}m)',
        page=up_page, x=up_x, y=up_y, width=plan_w, height=plan_h, visible=True,
    ))

    # 3b. 橋面板平面圖（下構：主梁＋隔梁）
    lo_cand_x = round(up_x + plan_w + 3.0 * k, 2)
    if up_page == 0 and plan_h <= avail_bot_h and lo_cand_x + plan_w <= sw - pad:
        lo_page, lo_x, lo_y = 0, lo_cand_x, round(tbh + 1.2 * k, 2)
    else:
        page_count = max(page_count, 2)
        lo_page = 1
        lo_x = round(up_x + plan_w + 3.0 * k, 2) if up_page == 1 else round(3.6 * k, 2)
        lo_y = round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_lower', kind=BLOCK_PLAN_LOWER,
        label=f'🗺 橋面板平面圖(下構：主梁＋隔梁) ({fw:.1f}×{sl:.1f}m)',
        page=lo_page, x=lo_x, y=lo_y, width=plan_w, height=plan_h, visible=True,
    ))

    # 3c. 橫斷面圖
    sec_cand_x = round(lo_x + plan_w + 3.0 * k, 2)
    if lo_page == 0 and sec_h <= avail_bot_h and sec_cand_x + sec_w <= sw - pad:
        sec_page, sec_x, sec_y = 0, sec_cand_x, round(tbh + 1.2 * k + max(0.0, (avail_bot_h - sec_h) * 0.5), 2)
    else:
        page_count = max(page_count, 2)
        sec_page = 1
        sec_x = round(min(sw - pad - sec_w, max(3.6 * k, lo_x + plan_w + 3.0 * k)), 2)
        sec_y = round(max(tbh + 1.2 * k, sh - pad - sec_h), 2)
    blocks.append(LayoutBlock(
        id='section', kind=BLOCK_SECTION, label=f'📐 橫斷面圖 ({fw:.1f}m)',
        page=sec_page, x=sec_x, y=sec_y, width=sec_w, height=sec_h, visible=True,
    ))

    # 3d. 多跨橋梁才有橋墩立面圖（單跨完全不加入）
    if span_count >= 2:
        pier_page = 1 if page_count >= 2 else 0
        pier_x = round(3.6 * k, 2)
        pier_y = round(tbh + 1.2 * k, 2)
        if pier_page == 0 and (pier_h > avail_bot_h or up_page == 0):
            page_count = max(page_count, 2)
            pier_page = 1
        blocks.append(LayoutBlock(
            id='pier', kind=BLOCK_PIER, label='🏛 橋墩立面圖(防落)',
            page=pier_page, x=pier_x, y=pier_y, width=pier_w, height=pier_h, visible=True,
        ))

    # 3e. 左側視圖／右側視圖（預設勾選關閉，需要標註側面劣化時一鍵勾選加入）
    side_page = max(1, page_count - 1) if page_count >= 2 else 0
    blocks.append(LayoutBlock(
        id='side_left', kind=BLOCK_SIDE_LEFT, label=f'📏 左側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(3.6 * k, 2), y=round(tbh + 1.5 * k, 2),
        width=side_w, height=side_h, visible=False,
    ))
    blocks.append(LayoutBlock(
        id='side_right', kind=BLOCK_SIDE_RIGHT, label=f'📏 右側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(3.6 * k + side_w + 2.5 * k, 2), y=round(tbh + 1.5 * k, 2),
        width=side_w, height=side_h, visible=False,
    ))

    # 4. 維修說明與通則（置於右下角）
    notes_w = round(22.0 * k, 2)
    notes_h = round(max(8.0, 4.5 + annotation_count * 3.8) * k, 2)
    notes_x = round(max(pad, sw - 2.0 * k - notes_w), 2)
    notes_y = round(tbh + 1.2 * k, 2)
    blocks.append(LayoutBlock(
        id='notes', kind=BLOCK_NOTES,
        label=f'📝 維修說明與通則 ({annotation_count}筆)' if annotation_count else '📝 通則說明',
        page=0, x=notes_x, y=notes_y, width=notes_w, height=notes_h, visible=True,
    ))

    plan = SheetLayoutPlan(scale=scale, page_count=page_count, blocks=blocks)
    fit_notes_block(plan, annotation_count)
    return plan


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
    return atomic_write_json(path, plan.to_dict())
