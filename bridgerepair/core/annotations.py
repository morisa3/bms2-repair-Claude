"""橋梁缺失位置標註資料模型（目前針對鋼筋外露修補，計價單位 m²；零 Qt 依賴）。

座標系統規範（統一左下角原點 (0, 0)，單位 m）：
- 平面圖（view = 'plan'，橋面板平面圖 S1～Sn）：
  - X 軸：由左至右（0 ～ 全寬 full_width_m）
  - Y 軸：由下往上沿里程方向（0 ～ 跨長 span_length_m）
  - 定位點：修補框左下角 (x, y)，尺寸 (width, height)，面積 area_m2 = round(width * height, 2)
- 立面圖（view = 'section' 橫斷面圖 / view = 'pier' 橋墩立面圖）：
  - 區分左側／右側（side = 'L' 或 'R'），對應工程標註 xL（距左緣）或 xR（距右緣）
  - Z 軸（y 欄）：由左下角基準面起算向上高度 (m)
  - 定位點：修補框左下角 (x, y)，xL = x，xR = max(0, ref_width - (x + width))
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .diaphragm import DeckPlanModel
from .folders import BASIC, atomic_write_json

ANNOTATIONS_FILE = 'annotations.json'
REPAIR_TYPE_REBAR = '鋼筋外露修補'
UNIT_M2 = 'm2'

VIEW_PLAN = 'plan'
VIEW_PLAN_UPPER = 'plan_upper'
VIEW_SECTION = 'section'
VIEW_PIER = 'pier'
VIEW_SIDE_LEFT = 'side_left'
VIEW_SIDE_RIGHT = 'side_right'
PLAN_VIEWS = (VIEW_PLAN, VIEW_PLAN_UPPER)
ELEVATION_VIEWS = (VIEW_SECTION, VIEW_PIER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT)
VALID_VIEWS = (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_PIER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT)

_REBAR_KEYWORDS = ('鋼筋外露', '保護層剝落', '鋼筋銹蝕', '鋼筋鏽蝕', '鋼筋裸露', '混凝土剝落')
_SIZE_2D_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*(cm|m)?\s*[xX×*＊]\s*(\d+(?:\.\d+)?)\s*(cm|m)?',
    re.IGNORECASE,
)
_AREA_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(?:m2|m²|平方公尺|㎡)', re.IGNORECASE)


def _round2(v: float) -> float:
    return round(float(v), 2)


def snap_val(v: float, step: float = 0.05) -> float:
    if step <= 0:
        return _round2(v)
    return _round2(round(float(v) / step) * step)


def parse_size_from_text(text: str | None) -> tuple[float, float] | None:
    """從檢測備註（例 '1.2m*0.8m'、'80cm×50cm'、'0.64m2'）解析初始修補寬高 (w_m, h_m)。"""
    s = str(text or '').strip()
    if not s:
        return None
    m = _SIZE_2D_RE.search(s)
    if m:
        w = float(m.group(1))
        u1 = (m.group(2) or '').lower()
        h = float(m.group(3))
        u2 = (m.group(4) or '').lower()
        if u1 == 'cm' or (not u1 and u2 == 'cm'):
            w /= 100.0
        if u2 == 'cm' or (not u2 and u1 == 'cm'):
            h /= 100.0
        if 0.05 <= w <= 50.0 and 0.05 <= h <= 50.0:
            return _round2(w), _round2(h)
    ma = _AREA_RE.search(s)
    if ma:
        area = float(ma.group(1))
        if 0.01 <= area <= 200.0:
            side = _round2(area ** 0.5)
            return max(0.1, side), max(0.1, _round2(area / max(0.1, side)))
    return None


@dataclass
class DefectAnnotation:
    """單筆缺失修補位置標註（預設針對鋼筋外露修補 m²）。"""

    id: str
    view: str = VIEW_PLAN                 # 'plan' | 'section' | 'pier'
    span_index: int = 1                   # 平面圖跨號 S1..Sn；橋墩圖為 P1..Pn-1
    x: float = 1.0                        # 左下角 X (m)
    y: float = 1.0                        # 左下角 Y (平面) 或 Z (立面) (m)
    width: float = 1.0                    # 修補寬度 W (m)
    height: float = 0.6                   # 修補長度/高度 H (m)
    side: str = ''                        # 立面左右側：'L'(xL) | 'R'(xR) | ''(平面不使用)
    target_no: str = ''                   # 對應 repair_targets 編號（例 'No.1'）
    der_id: str = ''                      # 對應 BMS2 劣化 ID
    component_code: str = ''              # 自動或手動對應構件編碼（例 '1S1-2', '1G2', 'P1'）
    repair_type: str = REPAIR_TYPE_REBAR
    unit: str = UNIT_M2
    note: str = ''

    @property
    def area_m2(self) -> float:
        return _round2(max(0.0, self.width) * max(0.0, self.height))

    def x_left_m(self) -> float:
        return _round2(max(0.0, self.x))

    def x_right_m(self, ref_width_m: float) -> float:
        return _round2(max(0.0, float(ref_width_m) - (self.x + self.width)))

    def resolved_side(self, ref_width_m: float) -> str:
        """立面左右側：若已明確指定 'L'/'R' 則尊重之，否則依修補框中心相對於全寬中心自動判讀。"""
        if self.side in ('L', 'R'):
            return self.side
        cx = self.x + self.width / 2.0
        return 'L' if cx <= float(ref_width_m) / 2.0 else 'R'

    def update_auto_side(self, ref_width_m: float) -> str:
        """拖動立面／側視標註後依目前中心自動更新左側 (L) 或右側 (R)。"""
        if self.view in ELEVATION_VIEWS:
            cx = self.x + self.width / 2.0
            self.side = 'L' if cx <= float(ref_width_m) / 2.0 else 'R'
        else:
            self.side = ''
        return self.side

    def position_tag(self, ref_width_m: float) -> str:
        """工程圖面與清單用定位字串（平面：X/Y；立面／側視：xL/xR 與 Z）。"""
        if self.view in PLAN_VIEWS:
            return f'X={self.x:.2f}m, Y={self.y:.2f}m'
        sd = self.resolved_side(ref_width_m)
        if sd == 'R':
            return f'xR={self.x_right_m(ref_width_m):.2f}m, Z={self.y:.2f}m'
        return f'xL={self.x_left_m():.2f}m, Z={self.y:.2f}m'

    def short_label(self) -> str:
        prefix = self.target_no or self.component_code or self.id
        return f'{prefix} ({self.area_m2:.2f}m²)'

    def to_cad_dict(self, ref_width_m: float = 0.0) -> dict:
        is_elev = self.view in ELEVATION_VIEWS
        sd = self.resolved_side(ref_width_m) if is_elev else ''
        return {
            'id': self.id,
            'target_no': self.target_no,
            'der_id': self.der_id,
            'repair_type': self.repair_type,
            'unit': self.unit,
            'view': self.view,
            'span_index': int(self.span_index),
            'span_or_pier': f'P{self.span_index}' if self.view == VIEW_PIER else f'S{self.span_index}',
            'component_code': self.component_code,
            'origin': 'bottom_left',
            'coord_mode': 'xLR_z' if is_elev else 'xy',
            'side': sd,
            'x': _round2(self.x),
            'y': _round2(self.y),
            'xL': self.x_left_m() if is_elev else None,
            'xR': self.x_right_m(ref_width_m) if (is_elev and ref_width_m > 0) else None,
            'z': _round2(self.y) if is_elev else None,
            'width': _round2(self.width),
            'height': _round2(self.height),
            'area_m2': self.area_m2,
            'note': self.note,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'DefectAnnotation':
        view = str(raw.get('view') or VIEW_PLAN)
        if view not in VALID_VIEWS:
            view = VIEW_PLAN
        return cls(
            id=str(raw.get('id') or 'ann_001'),
            view=view,
            span_index=max(1, int(raw.get('span_index') or 1)),
            x=_round2(float(raw.get('x') or 0.0)),
            y=_round2(float(raw.get('y') if raw.get('y') is not None else (raw.get('z') or 0.0))),
            width=max(0.10, _round2(float(raw.get('width') or 1.0))),
            height=max(0.10, _round2(float(raw.get('height') or 0.6))),
            side=str(raw.get('side') or '') if view in ELEVATION_VIEWS else '',
            target_no=str(raw.get('target_no') or ''),
            der_id=str(raw.get('der_id') or ''),
            component_code=str(raw.get('component_code') or ''),
            repair_type=str(raw.get('repair_type') or REPAIR_TYPE_REBAR),
            unit=str(raw.get('unit') or UNIT_M2),
            note=str(raw.get('note') or ''),
        )


def next_annotation_id(items: list[DefectAnnotation]) -> str:
    used = {a.id for a in items}
    n = 1
    while f'ann_{n:03d}' in used:
        n += 1
    return f'ann_{n:03d}'


def next_target_no(items: list[DefectAnnotation]) -> str:
    used = {a.target_no for a in items}
    n = 1
    while f'No.{n}' in used:
        n += 1
    return f'No.{n}'


def summarize_annotations(items: list[DefectAnnotation]) -> dict:
    total_area = _round2(sum(a.area_m2 for a in items))
    by_view: dict[str, dict] = {}
    for v in VALID_VIEWS:
        sub = [a for a in items if a.view == v]
        if sub:
            by_view[v] = {
                'count': len(sub),
                'area_m2': _round2(sum(a.area_m2 for a in sub)),
            }
    return {
        'repair_type': REPAIR_TYPE_REBAR,
        'unit': UNIT_M2,
        'count': len(items),
        'total_area_m2': total_area,
        'by_view': by_view,
    }


def detect_plan_component(plan_model: DeckPlanModel | None, x: float, y: float, w: float, h: float) -> str:
    """依修補框中心點自動判讀所屬平面構件編碼（橫隔梁 → 主梁 → 橋面板）。"""
    if plan_model is None:
        return ''
    cx = x + w / 2.0
    cy = y + h / 2.0
    for d in plan_model.diaphragms:
        half_t = max(0.25, d.thickness_m / 2.0 + 0.15)
        if d.x0 <= cx <= d.x1 and abs(cy - d.y_center_m) <= half_t:
            return d.code
    for g in plan_model.girders:
        if g.x_left - 0.10 <= cx <= g.x_right + 0.10:
            return g.code
    for sp in plan_model.slab_panels:
        if sp.x0 <= cx <= sp.x1 and sp.y0_m <= cy <= sp.y1_m:
            return sp.code
    return ''


def extract_rebar_targets(latest_scan: dict | None) -> list[dict]:
    """從最新期掃描結果篩出鋼筋外露／保護層剝落項目，供一鍵帶入圖面標註。"""
    if not isinstance(latest_scan, dict):
        return []
    out: list[dict] = []
    idx = 0
    for row in latest_scan.get('rows') or []:
        if not isinstance(row, dict):
            continue
        comp = str(row.get('component') or '').strip()
        code = str(row.get('location') or row.get('position') or '').strip()
        for d in row.get('defects') or []:
            if not isinstance(d, dict):
                continue
            f = d.get('fields') or {}
            det = str(d.get('deterioration') or f.get('deterioration') or '').strip()
            remark = str(f.get('remark') or '').strip()
            method = str(f.get('method') or '').strip()
            blob = f'{det} {remark} {method}'
            if not any(k in blob for k in _REBAR_KEYWORDS):
                continue
            idx += 1
            parsed = parse_size_from_text(remark) or parse_size_from_text(f.get('amount'))
            w, h = parsed if parsed else (1.0, 0.6)
            # 依構件名稱推測預設圖面
            if '橋墩' in comp or '墩' in comp or '帽梁' in comp:
                suggested_view = VIEW_PIER
            elif '護欄' in comp or '主梁' in comp or '大梁' in comp:
                suggested_view = VIEW_SECTION
            else:
                suggested_view = VIEW_PLAN
            out.append({
                'target_no': f'No.{idx}',
                'der_id': str(d.get('der_id') or ''),
                'component': comp,
                'code': code,
                'deterioration': det,
                'remark': remark,
                'width': w,
                'height': h,
                'suggested_view': suggested_view,
                'label': f'{code}{comp} {det}'.strip() + (f'（{w:.2f}×{h:.2f}m）' if parsed else ''),
            })
    return out


def load_annotations(folder: Path | str | None) -> list[DefectAnnotation]:
    if not folder:
        return []
    path = Path(folder) / BASIC / ANNOTATIONS_FILE
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    items = raw.get('items') if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    return [DefectAnnotation.from_dict(x) for x in items if isinstance(x, dict)]


def save_annotations(folder: Path | str, items: list[DefectAnnotation], *, ref_width_m: float = 0.0) -> Path:
    path = Path(folder) / BASIC / ANNOTATIONS_FILE
    payload = {
        'schema': 'bridgerepair.annotations/1',
        'summary': summarize_annotations(items),
        'items': [a.to_cad_dict(ref_width_m) for a in items],
    }
    return atomic_write_json(path, payload)
