"""僅供前後期對照的一對一配對；不以左欄資料覆寫本期。"""
import re
from .data import normalize_remark
from .reconcile import text_key


def pattern(fields):
    # 量式後的設計圖說不是樣態；無空格的 P6基礎裸露也須拆開。
    text=normalize_remark(fields.get('remark',''))
    text=re.split(r'\(',text,maxsplit=1)[0].strip().rstrip('。.')
    location=fields.get('d_location','')
    if location and text.startswith(location+' '):text=text[len(location):].strip()
    text=re.sub(r'^[APS]0*\d+(?:-[A-Za-z0-9]+)?[-]?','',text,flags=re.I).strip()
    text=re.sub(r'^(?:基樁|上游|下游)\s+','',text)
    text=re.sub(r'^橋墩基礎(?=混凝土|鋼筋)','',text)
    if not text:
        kind=text_key(fields.get('deterioration',''))
        text='' if any(mark in kind for mark in ('、','或')) or kind in ('其他損傷','其他','表面劣化','路堤損傷','保護設施損壞、移動或遺失') else kind
    text=re.sub(r'[、，,。．.；;：:\s/／()（）]','',text).upper()
    for a,b in (('生鏽','生銹'),('生锈','生銹'),('滲水','漏水'),('剝離','剝落'),('破損','剝落'),('木本植生','木本植物生長'),('草本植生','草本植物生長')):
        text=text.replace(a,b)
    return text
