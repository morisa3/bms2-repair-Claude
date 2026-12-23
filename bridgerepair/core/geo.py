"""總表／系統讀取的 GPS 座標文字解析（零 Qt 依賴）。"""
from __future__ import annotations

import re

LAT_RANGE = (20.0, 27.0)        # 臺灣本島與離島
LON_RANGE = (116.0, 123.0)


def parse_degree(text) -> float | None:
    """'23.6512'、'N 23.65°'、'23°39\\'04.3"'、'23 39 4.3' → 十進位度；無法判讀＝None。"""
    nums = re.findall(r'\d+(?:\.\d+)?', str(text if text is not None else '').replace('，', ' '))
    if not nums or len(nums) > 3:
        return None
    d, m, s = (float(n) for n in (nums + ['0', '0'])[:3])
    if len(nums) > 1 and ('.' in nums[0] or m >= 60 or s >= 60):
        return None
    return d + m / 60.0 + s / 3600.0


def taiwan_lat_lon(lat, lon) -> tuple[float, float] | None:
    """(緯度, 經度)；兩欄填反時自動對調，不在臺灣範圍或缺值＝None。"""
    a, b = parse_degree(lat), parse_degree(lon)
    if a is None or b is None:
        return None
    for la, lo in ((a, b), (b, a)):
        if LAT_RANGE[0] <= la <= LAT_RANGE[1] and LON_RANGE[0] <= lo <= LON_RANGE[1]:
            return round(la, 7), round(lo, 7)
    return None
