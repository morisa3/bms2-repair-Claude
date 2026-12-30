"""紐澤西式護欄重作（標準圖 ST-1）：依每公尺工程數量表展開成契約工項。"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .contract import Contract, Item
from .contract import key as name_key
from .model import Row, evaluate, normal_expr

DRAWING = 'ST-1'
TYPES = ('TYPE-A', 'TYPE-B')
GENERAL, MARINE = ENVS = ('一般環境', '海洋鹽害環境')
HOLES = 10                      # 每公尺植筋孔數
DRAIN_STEP = 4                  # 排水孔 15×30cm@400cm
# 每公尺數量：鋼筋合計 kg、混凝土 m³、模板 m²
PER_M = {'TYPE-A': (28.49, 0.243, 1.85), 'TYPE-B': (25.56, 0.24, 1.87)}


@dataclass
class Part:
    label: str
    per_m: float
    unit: str
    words: tuple[str, ...]      # 契約工項名稱須含有的文字


def parts(kind: str, env: str) -> list[Part]:
    steel, conc, form = PER_M[kind]
    sea = env == MARINE
    strength, cement = ('280', '第2型') if sea else ('210', '第1型')
    out = [Part('16φ鋼筋植筋', HOLES, '孔', ('鋼筋，', '植筋')), Part('鋼筋（13φ＋16φ）', steel, 'KG', ('鋼筋，', 'SD280'))]
    if sea:
        out.append(Part('鋼料熱浸鍍鋅', steel, 'KG', ('鋼料', '鍍鋅')))
    return out + [Part(f'{strength}kgf/cm² 結構用混凝土', conc, 'M3', ('結構用混凝土', f'{strength}kgf', cement)),
                  Part('鋼製模板', form, 'M2', ('鋼製模板',)) if kind == 'TYPE-A' else Part('普通模板，一般工程用', form, 'M2', ('普通模板', '一般工程'))]


def _find(contract: Contract, words) -> Item | None:
    """名稱含有全部文字的第一個工項。"""
    keys = [name_key(w) for w in words]
    return next((i for i in contract.items if all(k in name_key(i.name) for k in keys)), None)


def _times(per_m: float, length: str) -> str:
    return f'{per_m:g}*{length if re.fullmatch(r"[0-9.]+", length) else f"({length})"}'


def rows(contract: Contract, kind: str, env: str, length, *, no='', component='', deterioration='', drain=False, title='') -> list[Row]:
    """第一列為工法名稱與長度（單價、複價、項次留空），以下為工項。length＝公尺數或算式。契約沒有的工項照列名稱，由表格標紅提醒。"""
    length = normal_expr(length)
    out = [Row(title or f'紐澤西式護欄({kind})施作', length, no, component, deterioration, DRAWING, 'M')]
    for p in parts(kind, env):
        item = _find(contract, p.words)
        out.append(Row(item.name if item is not None else p.label, _times(p.per_m, length)))
    if drain:
        item, v = _find(contract, ('排水孔', '不銹鋼')), evaluate(length) or 0
        out.append(Row(item.name if item is not None else '不銹鋼排水孔', str(math.ceil(round(v / DRAIN_STEP, 6)))))
    return out


def pipe_of(method: str) -> str:
    """工法是否為護欄上方加高鋼管；是的話回傳單管、雙管或三管（只寫「鋼管加高」為單管）。"""
    if m := re.search(r'(單|雙|三)管', method):
        return m[0]
    return '單管' if re.search(r'鋼管[^，,+＋]*加高', method) else ''


def kind_of(method: str) -> str:
    """維修工法文字是否為紐澤西護欄重作；是的話回傳型式（沒寫型式為 TYPE-A）。"""
    s = re.sub('T(?:YPE|PYE|YEP)', 'TYPE', name_key(method).upper())            # 常見的拼字錯誤 Tpye 也認得
    if not ('護欄' in s and re.search('重作|重做|施作|新作|新設|改建', s) and ('紐澤西' in s or 'TYPE' in s)) or '活動' in s:
        return ''
    return 'TYPE-B' if re.search(r'TYPE[-－]?B|B型', s) else 'TYPE-A'
