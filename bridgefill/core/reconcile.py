"""前期完整資料與本期輸入協調；數量相同的摘要可還原上期量式。"""
import re
import unicodedata
from .data import compact, normalize_remark


def text_key(value):
    return compact(unicodedata.normalize('NFKC', str(value or '')))


def deterioration_key(value):
    return text_key(value).replace('混凝土結構裂縫','混凝土裂縫')


def description(value, location=''):
    text = normalize_remark(value)
    text = re.sub(r'[。.]?\([^()]+\)(?:\*\d+(?:\.\d+)?)?$', '', text).strip().rstrip('。.')
    if location and text.startswith(location+' '):
        text = text[len(location):].strip()
    else:
        text = re.sub(r'^[A-Za-z0-9][^\s]*\s+', '', text)
    return text_key(text)
