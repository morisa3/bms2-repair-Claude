"""圖塊內容微調：排版頁對單一圖塊內的文字、註解、圖名與圖形所做的位移與斷句，於 DXF 畫完後套用（預覽與匯出同源）。

存在 LayoutBlock.tweaks：{鍵: {dx, dy, text, base}}，dx／dy 為圖紙 1:100 的公尺，改比例時跟著縮放。
鍵：graphic 圖形（含尺寸與引線）、title 圖名與比例、note#n 註解、t:文字#n 其他文字、c:編號 引線說明的斷句、
dim:… 尺寸線（連同數字，只能沿垂直尺寸線的方向移動；同一條線上的連續尺寸一起動），
hide 為 True 者不畫（整排，或 Dim.hide_key 的單一段）。
斷句只增減換行，文字內容改變時該段自動改回新內容，不會留下過時的數字。
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from ezdxf.enums import TextEntityAlignment

from ..annotations import squash
from ..sheet_layout import BLOCK_LOCAL_DETAIL, BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO, BLOCK_PHOTOS, BLOCK_QTY_TABLE, BLOCK_SECTION_DETAIL
from . import _state
from .page_check import _collect, _Ink, _text_box, bbox_of
from .primitives import _add_mtext

GRAPHIC, TITLE, DIM = 'graphic', 'title', 'dim:'
_FIXED_KINDS = (BLOCK_PHOTO, BLOCK_PHOTOS, BLOCK_LOCATION, BLOCK_NOTES, BLOCK_QTY_TABLE)
_NOTE_KINDS = (BLOCK_SECTION_DETAIL, BLOCK_LOCAL_DETAIL)        # 圖形下方另有註解，圖形移動時註解不動
_FIELD = re.compile(r'^(維修位置|劣化類型|維修工法|備註|[AVL]=)')
_SCALE = re.compile(r'^(N\.T\.S\.|1:\d+)$')
_ATTACH = {'LEFT': 1, 'CENTER': 2, 'MIDDLE': 2, 'RIGHT': 3}


def can_tweak(blk) -> bool:
    return blk is not None and blk.kind not in _FIXED_KINDS


# ------------------------------------------------------------ 引線說明的斷句
class BrokenText(str):
    """已由使用者斷好行的引線說明；loose＝內容已變、需重新自動斷行的行號。"""
    loose: frozenset = frozenset()


def _fields(text: str) -> list[tuple[str, str]]:
    out: list[list[str]] = [['', '']]
    for ln in str(text).split('\n'):
        m = _FIELD.match(ln)
        if m:
            out.append([m[1], ln])
        else:
            out[-1][1] = f'{out[-1][1]}\n{ln}' if out[-1][1] else ln
    return [(a, b) for a, b in out]


def callout_text(key: str, auto: str) -> str:
    """套用排版頁的斷句：各欄（維修位置、工法、數量…）內容沒變才沿用，改過的欄位用新內容。"""
    saved = _state.ACTIVE_BREAKS.get(f'c:{key}') or {}
    text, base = str(saved.get('text') or ''), str(saved.get('base') or '')
    if not text or squash(text) != squash(base):
        return auto
    mine, old = _fields(text), _fields(base)
    if [h for h, _t in mine] != [h for h, _t in old]:
        return BrokenText(text) if auto == base else auto
    keep = {(h, o): t for (h, t), (_h, o) in zip(mine, old)}
    lines, loose = [], set()
    for h, t in _fields(auto):
        if (h, t) not in keep:
            loose.update(range(len(lines), len(lines) + t.count('\n') + 1))
        lines += keep.get((h, t), t).split('\n')
    if len(loose) == len(lines):
        return auto
    out = BrokenText('\n'.join(lines))
    out.loose = frozenset(loose)
    return out


# ------------------------------------------------------------ 圖塊內的圖元
@dataclass
class _Part:
    key: str                    # 圖形（線條、剖面線）為 GRAPHIC
    space: object               # 所在的 layout（模型空間或圖塊定義）
    index: int
    entity: object
    frame: tuple = (0.0, 1.0, 0.0, 0.0)     # 圖塊定義 → 模型空間：(旋轉角, 倍率, x, y)
    follow: bool = True         # 圖形移動時跟著動

    def to_model(self, x: float, y: float) -> tuple[float, float]:
        rot, sc, ox, oy = self.frame
        c, s = math.cos(rot), math.sin(rot)
        return ox + (x * c - y * s) * sc, oy + (x * s + y * c) * sc

    def move(self, dx: float, dy: float):
        rot, sc, _ox, _oy = self.frame
        c, s = math.cos(rot), math.sin(rot)
        self.entity.translate((dx * c + dy * s) / sc, (dy * c - dx * s) / sc, 0.0)


def _block_entities(doc, block_id: str):
    msp = doc.modelspace()
    owners = _state.OWNERS
    ents = msp.entity_space.entities
    for n, (start, bid, _page) in enumerate(owners):
        if bid != block_id:
            continue
        for i in range(start, owners[n + 1][0] if n + 1 < len(owners) else len(ents)):
            e = ents[i]
            if e.dxftype() == 'INSERT' and e.dxf.name in doc.blocks:
                sub, p = doc.blocks[e.dxf.name], e.dxf.insert
                frame = (math.radians(float(e.dxf.rotation or 0.0)), float(e.dxf.get('xscale', 1.0) or 1.0), p.x, p.y)
                for j, s in enumerate(sub.entity_space.entities):
                    yield sub, j, s, frame
            else:
                yield msp, i, e, (0.0, 1.0, 0.0, 0.0)


def _rename(blk, old: str, new: str):
    """8.20 以前局部斷面圖的文字位置以文字內容為代號，換成固定代號。"""
    if old in blk.tweaks:
        t = blk.tweaks.pop(old)
        blk.tweaks.setdefault(new, t)


def _parts(doc, blk) -> list[_Part]:
    out, seen, after_title = [], Counter(), False
    for space, i, e, frame in _block_entities(doc, blk.id):
        et = e.dxftype()
        key, follow = GRAPHIC, True
        if e.dxf.handle in _state.CALLOUT_HANDLES:
            key = ''                                        # 引線說明另有自己的拖曳方式
        elif et == 'TEXT':
            raw = str(e.dxf.text)
            title = raw.upper().startswith('%%U')
            scale, after_title = after_title and bool(_SCALE.match(raw)), title
            if title or scale:                              # 圖名下一行是比例，一起移動
                key, follow = TITLE, False
            else:
                name = e.plain_text().strip()[:40]
                key = f't:{name}#{seen[name]}'
                seen[name] += 1
                if tag := _state.TEXT_KEYS.get(e.dxf.handle):
                    _rename(blk, key, tag)
                    key = tag
        elif tag := _state.TEXT_KEYS.get(e.dxf.handle):
            first = e.plain_text().strip()[:1]
            _rename(blk, f't:{first}#{seen[first]}', tag)
            seen[first] += 1
            key = tag
        elif et == 'MTEXT':
            follow = blk.kind not in _NOTE_KINDS
            key = f'note#{seen[""]}'
            seen[''] += 1
        out.append(_Part(key, space, i, e, frame, follow))
    return out


def _set_text(p: _Part, text: str):
    """換上斷句後的文字；單行文字（TEXT）改成同位置、同字高的多行文字。"""
    e = p.entity
    if e.dxftype() == 'MTEXT':
        e.text = text.replace('\n', '\\P')
        e.dxf.width = 0.0
        return
    align, pos, _p2 = e.get_placement()
    name = TextEntityAlignment(align).name
    row = 0 if name.startswith('TOP') else 1 if name.startswith('MIDDLE') else 2
    col = next((v for k, v in _ATTACH.items() if name.endswith(k)), 1)
    if str(e.dxf.text).upper().startswith('%%U'):
        text = '\n'.join(f'%%U{ln}' for ln in text.split('\n'))
    new = _add_mtext(p.space, text, pos.x, pos.y, float(e.dxf.height), layer=e.dxf.layer, attachment_point=row * 3 + col,
                     rotation=float(e.dxf.get('rotation', 0.0) or 0.0))
    ents = p.space.entity_space.entities        # 維持原本的先後順序（圖元屬於哪個圖塊以序號判斷）
    ents.pop()
    ents[p.index] = new
    p.space.doc.entitydb.delete_entity(e)
    p.entity = new


# ------------------------------------------------------------ 尺寸線
def _dims_of(blk) -> dict[str, list]:
    """圖塊內可移動的尺寸 {鍵: [Dim]}。局部斷面圖除外：製圖區同一張圖的尺寸線是固定的。"""
    out: dict[str, list] = {}
    if blk.kind == BLOCK_LOCAL_DETAIL:
        return out
    chains: dict[tuple, str] = {}
    seen: Counter = Counter()
    for d in _state.DIMS:
        if d.block != blk.id:
            continue
        if not d.key:
            ax, side = 'h' if d.horiz else 'v', '+' if d.high else '-'
            if d.owner:                             # 缺失尺寸：製圖區改過預設側別後，舊的位移不再適用
                d.key, d.hide_key = f'{DIM}{d.owner}:{ax}{side}', f'{DIM}{d.owner}:{ax}'
            else:
                line = (ax, side, round(d.v, 4), d.ents[0].dxf.owner)
                if line not in chains:
                    name = f'{DIM}{ax}{side}:{d.label}'
                    chains[line] = f'{name}#{seen[name]}'
                    seen[name] += 1
                d.key = chains[line]
                d.hide_key = f'{d.key}/{len(out.get(d.key, ()))}:{d.label}'     # 第幾段＋數字都相同才視為同一道，避免誤刪
        out.setdefault(d.key, []).append(d)
    return out


def hidden_dims(blk) -> list[str]:
    """圖塊內已刪除的尺寸。"""
    return [k for k, t in blk.tweaks.items() if t.get('hide')]


def _delete_dims(doc, dims: list):
    """移除尺寸的線與數字；模型空間的圖元以序號判斷屬於哪個圖塊，序號一併調整。"""
    gone = {id(e) for d in dims for e in d.ents}
    ids = {id(d) for d in dims}
    msp, at, removed = doc.modelspace(), [], 0
    for e in msp.entity_space.entities:
        at.append(removed)
        removed += id(e) in gone
    at.append(removed)
    _state.OWNERS[:] = [(start - at[start], *rest) for start, *rest in _state.OWNERS]
    _state.DIMS[:] = [d for d in _state.DIMS if id(d) not in ids]
    for space in (msp, *(b for b in doc.blocks if b.block_record_handle != msp.block_record_handle)):
        if any(id(e) in gone for e in space.entity_space.entities):
            for e in [e for e in space.entity_space.entities if id(e) in gone]:
                space.delete_entity(e)


def _dim_axis(d, frame) -> tuple[float, float]:
    """尺寸線可移動的方向（圖頁座標的單位向量 × 倍率）。"""
    c, s = math.cos(frame[0]), math.sin(frame[0])
    return (-s * frame[1], c * frame[1]) if d.horiz else (c * frame[1], s * frame[1])


def _placed_dims(blk, parts, k: float):
    """逐一列出 (鍵, Dim, 圖塊框, 微調的位移)；位移為圖塊內座標。"""
    frames = {p.entity.dxf.handle: p.frame for p in parts}
    for key, dims in _dims_of(blk).items():
        t = blk.tweaks.get(key) or {}
        for d in dims:
            frame = frames.get(d.ents[0].dxf.handle)
            if frame is not None:
                ax, ay = _dim_axis(d, frame)
                yield key, d, frame, (float(t.get('dx') or 0.0) * ax + float(t.get('dy') or 0.0) * ay) * k / frame[1] ** 2


def _dim_info(d, frame, off: float) -> dict:
    """排版頁用：可移動的軸向，以及整道移到對側所需的位移（圖頁座標）與方向名稱。"""
    ax, ay = _dim_axis(d, frame)
    out = {'axis': 'y' if abs(ay) > abs(ax) else 'x'}
    if d.far is not None and d.ext is not None:
        here, there = d.v + off, d.far + (d.ext - d.v)
        flipped = abs(here - d.far) < abs(here - d.ext)
        go = d.v - here if flipped else there - here
        mx, my = go * ax, go * ay
        out['flip'] = (mx, my, ('上方' if my > 0 else '下方') if out['axis'] == 'y' else ('右側' if mx > 0 else '左側'))
    return out


def _base_text(p: _Part) -> str:
    return p.entity.plain_text().strip('\n')


def apply_tweaks(doc, plan, linked: set[str] = frozenset()):
    """套用各圖塊的微調；linked＝與其他圖面對齊投影的圖塊，圖形不可單獨移動。"""
    k = plan.k
    _state.LINKED = set(linked)
    _state.TWEAK_PARTS.clear()
    gone: list = []
    for blk in plan.blocks:
        if not blk.visible or not blk.tweaks or not can_tweak(blk):
            continue
        parts = _parts(doc, blk)
        if hidden := set(hidden_dims(blk)):
            dead = [d for key, dims in _dims_of(blk).items() for d in dims if key in hidden or d.hide_key in hidden]
            handles = {e.dxf.handle for d in dead for e in d.ents}
            parts = [p for p in parts if p.entity.dxf.handle not in handles]
            gone += dead
        for _key, d, _frame, off in _placed_dims(blk, parts, k):
            if off:
                d.move_to(d.v + off)
        texts = {}
        placed = {h: t for b, h, t in _state.CLEAN_NOTES if b == blk.id}      # 橋面清理說明：位移與斷句畫圖時已套用
        g = {} if blk.id in linked else blk.tweaks.get(GRAPHIC) or {}
        gx, gy = float(g.get('dx') or 0.0) * k, float(g.get('dy') or 0.0) * k
        for p in parts:
            t = (blk.tweaks.get(p.key) or {}) if p.key and p.key != GRAPHIC else {}
            if p.entity.dxf.handle in placed:
                texts[p.key], t = placed[p.entity.dxf.handle], {}
            if p.key not in ('', GRAPHIC) and p.key not in texts:
                texts[p.key] = _base_text(p)
                if t.get('text') and squash(t['text']) == squash(texts[p.key]):
                    grow = t['text'].count('\n') if p.key == TITLE else 0
                    _set_text(p, t['text'])
                    if grow:            # 圖名變多行，比例往下讓
                        _shift_scale(parts, p, grow)
            dx = (gx if p.follow else 0.0) + float(t.get('dx') or 0.0) * k
            dy = (gy if p.follow else 0.0) + float(t.get('dy') or 0.0) * k
            if dx or dy:
                p.move(dx, dy)
        if gx or gy:
            for rec in _state.CALLOUTS_OUT:
                if rec.get('blk') == blk.id:
                    x0, y0, x1, y1 = rec['rect']
                    rec['rect'] = (x0 + gx, y0 + gy, x1 + gx, y1 + gy)
        _state.TWEAK_PARTS[blk.id] = (parts, texts)
    if gone:
        _delete_dims(doc, gone)


def _shift_scale(parts, title: _Part, lines: int):
    down = lines * float(title.entity.dxf.char_height) * 1.67
    for p in parts:
        if p.key == TITLE and p is not title:
            p.entity.translate(0.0, -down, 0.0)


def body_top(doc, blk) -> float | None:
    """圖塊內圖形、尺寸與文字的上緣（模型座標）；引線說明、引線與剖面線不計。"""
    tops = []
    for space, i, e, frame in _block_entities(doc, blk.id):
        et = e.dxftype()
        if et == 'HATCH' or e.dxf.handle in _state.CALLOUT_HANDLES or (et == 'LINE' and e.dxf.layer == '1'):
            continue
        box = _model_box(_Part('', space, i, e, frame), exact=False)
        if box is not None:
            tops.append(box[3])
    return max(tops, default=None)


# ------------------------------------------------------------ 排版頁可點選的項目
def _measure(e) -> tuple[float, float] | None:
    """以實際字型量文字大小；量不出來時由 _text_box 估算。"""
    from ezdxf.tools.text_size import mtext_size, text_size
    try:
        if e.dxftype() == 'MTEXT':
            s = mtext_size(e)
            return (s.total_width, s.total_height) if s.total_width > 0 else None
        s = text_size(e)
        return (s.width, float(e.dxf.height)) if s.width > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _model_box(p: _Part, exact: bool = True) -> tuple[float, float, float, float] | None:
    if p.entity.dxftype() in ('TEXT', 'MTEXT'):
        got = _text_box(p.entity, _measure(p.entity) if exact else None)
        box = got[1] if got else None
    else:
        ink = _Ink()
        _collect(p.entity, ink, 0.0, 0.0, False)
        box = bbox_of(ink)
    if box is None:
        return None
    pts = [p.to_model(x, y) for x in box[::2] for y in box[1::2]]
    return min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)


def page_elements(doc, plan, block_id: str) -> list[dict]:
    """最近一次建立的 DXF 中，該圖塊可微調的項目 [{key, rect（圖頁座標）, text, base}]；圖形排最前面。"""
    blk = next((b for b in plan.blocks if b.id == block_id and b.visible), None)
    if not can_tweak(blk):
        return []
    parts, base = _state.TWEAK_PARTS.get(blk.id) or (_parts(doc, blk), {})
    ox, oy = plan.model_origin_of_page(blk.page)
    dims, info, number = {}, {}, {p.entity.dxf.handle: p.key for p in parts}
    for key, d, frame, off in _placed_dims(blk, parts, plan.k):
        info.setdefault(key, {**_dim_info(d, frame, off), 'hide': d.hide_key, 'segments': 0})['segments'] += 1
        if info[key]['segments'] > 1:
            info[key]['hide'] = key             # 連續尺寸：點線是整排，點數字是單一段
        if num := number.get(d.ents[-1].dxf.handle):
            info[num] = {'hide': d.hide_key}
        dims.update({e.dxf.handle: key for e in d.ents[:-1]})
    boxes: dict[str, list[float]] = {}
    texts: dict[str, str] = {}
    for p in parts:
        if p.key == '':
            continue
        if p.key == GRAPHIC and blk.id in _state.LINKED:
            continue
        box = _model_box(p)
        if box is None:
            continue
        keys = {p.key, dims.get(p.entity.dxf.handle, p.key)} | ({GRAPHIC} if p.follow and blk.id not in _state.LINKED else set())
        for key in keys:
            o = boxes.get(key)
            boxes[key] = list(box) if o is None else [min(o[0], box[0]), min(o[1], box[1]), max(o[2], box[2]), max(o[3], box[3])]
        if p.key != GRAPHIC:
            texts.setdefault(p.key, _base_text(p))
    return [{'key': key, 'rect': (x0 - ox, y0 - oy, x1 - ox, y1 - oy), 'text': texts.get(key, ''), 'base': base.get(key, texts.get(key, '')), **info.get(key, {})}
            for key, (x0, y0, x1, y1) in sorted(boxes.items(), key=lambda kv: kv[0] != GRAPHIC)]
