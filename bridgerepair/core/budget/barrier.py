"""紐澤西式護欄重作（標準圖 ST-1）：辨識工法文字；展開的工項與每公尺數量見 breakdown.py 的內建範本。"""
from __future__ import annotations

import re

from .contract import Contract
from .contract import key as name_key
from .model import Row

DRAWING = 'ST-1'
TYPES = ('TYPE-A', 'TYPE-B')
GENERAL, MARINE = ENVS = ('一般環境', '海洋鹽害環境')
HOLES = 10                      # 每公尺植筋孔數（沒有標題列的舊資料用來反算長度）


def rows(contract: Contract, kind: str, env: str, length, *, drain=False, **kw) -> list[Row]:
    """依範本展開一種型式的護欄；drain＝另列選用工項（排水孔）。"""
    from . import breakdown
    return breakdown.rows(breakdown.get(kind), contract, env, length, optional=drain, **kw)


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
