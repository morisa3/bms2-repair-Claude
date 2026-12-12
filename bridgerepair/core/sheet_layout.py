"""出圖排版預覽與多頁圖框模型（鎖定 S-1~S-6(斗六).dxf 實測圖框 79.4×55.4 @ 1:100；零 Qt 依賴）。

圖框基準：
- 來自 S-1~S-6(斗六).dxf Paper Space 視埠實測：在 1:100 比例下，單頁模型空間有效圖框為 79.4m × 55.4m，
  底部保留 5.5m 標題欄區，有效繪圖高度為 49.9m；多頁（S-1、S-1a、S-1b…）於模型空間依垂直間距堆疊。
- 切換 1:50 / 1:100 / 1:200 時，圖框涵蓋公尺數依比例縮放（1:50 為 39.7×27.7m、1:200 為 158.8×110.8m），
  而橋梁本體維持 1:1 真實公尺尺寸，可即時判斷剩餘空間是否足夠或需新增附頁。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .folders import BASIC, atomic_write_json

SHEET_LAYOUT_FILE = 'sheet_layout.json'

# S-1~S-6(斗六).dxf 實測單頁有效圖框尺寸（1:100 基準，單位 m）
BASE_SHEET_W_M = 79.4
BASE_SHEET_H_M = 55.4
BASE_TITLE_BAR_H_M = 5.5
BASE_PAGE_STEP_Y_M = 60.4
VALID_SCALES = (50, 100, 200)

BLOCK_LOCATION = 'location'
BLOCK_PHOTOS = 'photos'
BLOCK_SECTION = 'section'
BLOCK_PLAN = 'plan'
BLOCK_PIER = 'pier'
BLOCK_NOTES = 'notes'


def page_code(page_index: int) -> str:
    """0 → 'S-1'，1 → 'S-1a'，2 → 'S-1b'…"""
    if page_index <= 0:
        return 'S-1'
    suffix = chr(ord('a') + min(25, page_index - 1))
    return f'S-1{suffix}'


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

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'kind': self.kind,
            'label': self.label,
            'page': int(self.page),
            'x': round(float(self.x), 2),
            'y': round(float(self.y), 2),
            'width': round(float(self.width), 2),
            'height': round(float(self.height), 2),
            'visible': bool(self.visible),
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'LayoutBlock':
        return cls(
            id=str(raw.get('id') or 'block'),
            kind=str(raw.get('kind') or BLOCK_NOTES),
            label=str(raw.get('label') or ''),
            page=max(0, int(raw.get('page') or 0)),
            x=round(float(raw.get('x') or 0.0), 2),
            y=round(float(raw.get('y') or 0.0), 2),
            width=max(1.0, round(float(raw.get('width') or 10.0), 2)),
            height=max(1.0, round(float(raw.get('height') or 8.0), 2)),
            visible=bool(raw.get('visible', True)),
        )


@dataclass
class SheetLayoutPlan:
    """整座橋的多頁出圖排版計畫。"""

    scale: int = 100
    page_count: int = 1
    blocks: list[LayoutBlock] = field(default_factory=list)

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

    def blocks_on_page(self, page: int) -> list[LayoutBlock]:
        return [b for b in self.blocks if b.visible and b.page == page]

    def model_origin_of_page(self, page: int) -> tuple[float, float]:
        """第 page 頁圖框左下角在模型空間的座標 (ox, oy)。"""
        return 0.0, round(-int(page) * self.page_step_y_m, 2)

    def block_model_origin(self, block: LayoutBlock) -> tuple[float, float]:
        px, py = self.model_origin_of_page(block.page)
        return round(px + block.x, 2), round(py + block.y, 2)

    def check_issues(self) -> list[str]:
        """檢查是否有區塊超出有效圖框（含底部標題欄）或同頁區塊重疊。"""
        issues: list[str] = []
        sw, sh, tbh = self.sheet_width_m, self.sheet_height_m, self.title_bar_h_m
        for p in range(self.page_count):
            vis = self.blocks_on_page(p)
            p_tag = page_code(p)
            for b in vis:
                if b.x < -0.05 or b.x + b.width > sw + 0.05 or b.y < tbh - 0.05 or b.y + b.height > sh + 0.05:
                    issues.append(f'{p_tag}「{b.label}」超出有效圖框範圍')
            for i in range(len(vis)):
                a = vis[i]
                for j in range(i + 1, len(vis)):
                    c = vis[j]
                    ox = min(a.x + a.width, c.x + c.width) - max(a.x, c.x)
                    oy = min(a.y + a.height, c.y + c.height) - max(a.y, c.y)
                    if ox > 0.25 and oy > 0.25:
                        issues.append(f'{p_tag}「{a.label}」與「{c.label}」重疊')
        return issues

    def to_dict(self) -> dict:
        return {
            'schema': 'bridgerepair.sheet_layout/1',
            'scale': int(self.scale),
            'page_count': int(self.page_count),
            'sheet_width_m': self.sheet_width_m,
            'sheet_height_m': self.sheet_height_m,
            'blocks': [b.to_dict() for b in self.blocks],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'SheetLayoutPlan':
        sc = int(raw.get('scale') or 100)
        if sc not in VALID_SCALES:
            sc = 100
        blocks = [LayoutBlock.from_dict(x) for x in (raw.get('blocks') or []) if isinstance(x, dict)]
        max_p = max((b.page for b in blocks), default=0)
        pc = max(1, int(raw.get('page_count') or 1), max_p + 1)
        return cls(scale=sc, page_count=pc, blocks=blocks)


def build_default_layout(
    *,
    full_width_m: float,
    span_length_m: float,
    span_count: int = 1,
    girder_height_m: float = 1.0,
    pier_height_m: float = 3.5,
    photo_count: int = 0,
    annotation_count: int = 0,
    scale: int = 100,
) -> SheetLayoutPlan:
    """依工程師 4 步驟做圖習慣自動產出初始圖框排版（位置圖＋照片置頂、基本圖置於剩餘空間、塞不下自動分頁）。"""
    scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    sw = round(BASE_SHEET_W_M * k, 2)
    sh = round(BASE_SHEET_H_M * k, 2)
    tbh = round(BASE_TITLE_BAR_H_M * k, 2)
    pad = round(2.2 * k, 2)

    fw = max(2.0, float(full_width_m or 8.5))
    sl = max(3.0, float(span_length_m or 15.0))
    sec_w = round(fw + 3.0 * k, 2)
    sec_h = round(max(2.5, girder_height_m + 1.8) + 2.5 * k, 2)
    plan_w = round(fw + 3.2 * k, 2)
    plan_h = round(sl + 3.2 * k, 2)
    pier_w = round(fw + 3.0 * k, 2)
    pier_h = round(max(3.5, pier_height_m + 2.2) + 2.2 * k, 2)

    loc_w, loc_h = round(14.0 * k, 2), round(12.0 * k, 2)
    photo_rows = max(1, (max(1, photo_count) + 2) // 3)
    photo_cols = min(3, max(1, photo_count)) if photo_count > 0 else 2
    ph_w = round(photo_cols * 7.8 * k + max(0, photo_cols - 1) * 1.2 * k, 2)
    ph_h = round(photo_rows * 7.2 * k, 2)

    notes_w = round(22.0 * k, 2)
    notes_h = round(max(9.0, 4.5 + annotation_count * 4.2) * k, 2)

    blocks: list[LayoutBlock] = []
    # 1. 位置圖（左上角）
    loc_x = pad
    loc_y = round(sh - pad - loc_h, 2)
    blocks.append(LayoutBlock(
        id='location', kind=BLOCK_LOCATION, label='📍 橋梁位置圖＋座標＋指北針',
        page=0, x=loc_x, y=loc_y, width=loc_w, height=loc_h, visible=True,
    ))

    # 2. 05.otherPic 照片格陣（緊鄰位置圖右側）
    ph_x = round(loc_x + loc_w + 2.0 * k, 2)
    ph_y = round(sh - pad - ph_h, 2)
    blocks.append(LayoutBlock(
        id='photos', kind=BLOCK_PHOTOS,
        label=f'📷 05.otherPic 照片 ({photo_count}張)' if photo_count else '📷 劣化／現場照片區',
        page=0, x=ph_x, y=ph_y, width=ph_w, height=ph_h, visible=True,
    ))

    # 3. 剩餘下方空間放置橫斷面圖、橋面板平面圖、橋墩立面圖（若塞不下自動排入附頁 S-1a）
    top_used_y = min(loc_y, ph_y) - 1.8 * k
    avail_bot_h = max(0.0, top_used_y - (tbh + pad))
    page_count = 1

    # 橫斷面圖優先放第 1 頁左下
    sec_page = 0 if (sec_h <= avail_bot_h and sec_w <= sw - 2 * pad) else 1
    if sec_page == 0:
        sec_x, sec_y = pad, round(tbh + pad, 2)
    else:
        page_count = max(page_count, 2)
        sec_x, sec_y = pad, round(sh - pad - sec_h, 2)
    blocks.append(LayoutBlock(
        id='section', kind=BLOCK_SECTION, label=f'📐 橫斷面圖 ({fw:.1f}m)',
        page=sec_page, x=sec_x, y=sec_y, width=sec_w, height=sec_h, visible=True,
    ))

    # 橋面板平面圖：若能塞進第 1 頁剩餘空間就放第 1 頁，否則自動放附頁 S-1a
    plan_cand_x = round(sec_x + sec_w + 3.0 * k, 2) if sec_page == 0 else pad
    plan_fits_p0 = (
        sec_page == 0
        and plan_h <= avail_bot_h
        and plan_cand_x + plan_w <= sw - pad
    )
    if plan_fits_p0:
        plan_page, plan_x, plan_y = 0, plan_cand_x, round(tbh + pad, 2)
    else:
        page_count = max(page_count, 2)
        plan_page = 1
        plan_x = round(sec_x + sec_w + 3.5 * k, 2) if sec_page == 1 else pad
        plan_y = round(max(tbh + pad, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan', kind=BLOCK_PLAN, label=f'🗺 橋面板平面圖 S1 ({fw:.1f}×{sl:.1f}m)',
        page=plan_page, x=plan_x, y=plan_y, width=plan_w, height=plan_h, visible=True,
    ))

    # 多跨橋梁才有橋墩立面圖（單跨完全不加入）
    if span_count >= 2:
        pier_cand_x = round(plan_x + plan_w + 3.0 * k, 2)
        if pier_cand_x + pier_w <= sw - pad and pier_h <= (avail_bot_h if plan_page == 0 else sh - tbh - 2 * pad):
            pier_page, pier_x, pier_y = plan_page, pier_cand_x, plan_y
        else:
            page_count = max(page_count, 2)
            pier_page = 1
            pier_x = round(min(sw - pad - pier_w, max(pad, plan_x + plan_w + 3.0 * k)), 2)
            pier_y = round(tbh + pad, 2)
        blocks.append(LayoutBlock(
            id='pier', kind=BLOCK_PIER, label='🏛 橋墩立面圖(防落)',
            page=pier_page, x=pier_x, y=pier_y, width=pier_w, height=pier_h, visible=True,
        ))

    # 4. 維修說明與通則（置於第 1 頁右側或最後一頁右側）
    notes_x = round(max(pad, sw - pad - notes_w), 2)
    notes_y = round(max(tbh + pad, sh - pad - notes_h), 2)
    if ph_x + ph_w + 1.0 * k > notes_x:
        notes_y = round(tbh + pad, 2)
    blocks.append(LayoutBlock(
        id='notes', kind=BLOCK_NOTES,
        label=f'📝 維修說明與通則 ({annotation_count}筆)' if annotation_count else '📝 通則說明',
        page=0, x=notes_x, y=notes_y, width=notes_w, height=notes_h, visible=True,
    ))

    return SheetLayoutPlan(scale=scale, page_count=page_count, blocks=blocks)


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
