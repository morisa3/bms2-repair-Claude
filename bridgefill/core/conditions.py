"""Excel 備註中明確的主頁型式／高度條件；未知條件交人工。"""
import re
from .data import compact


TYPE_CORRECTION=re.compile(r'(?:若|但)?劣化類型填成\s*[\[【「]([^\]】」]+)[\]】」][，,]?則(?:直接)?修正成\s*[\[【「]([^\]】」]+)[\]】」](?:後使用)?')


def keyword_groups(note):
    """各組內為 AND，組間為 OR；型式、寬度門檻不當作缺失關鍵字。"""
    excluded = [match.span() for match in re.finditer(
        r'先判讀是否為\s*[\[【「][^\]】」]+[\]】」]|裂縫寬度[^，,。;；]*', note)]
    excluded.extend(match.span() for match in TYPE_CORRECTION.finditer(note))
    words = [match for match in re.finditer(r'[\[【「]([^\]】」]+)[\]】」]', note)
             if not any(start <= match.start() < end for start, end in excluded)]
    groups = []
    previous = None
    for match in words:
        choices = tuple(piece.strip() for piece in re.split(r'[|｜]', match[1]) if piece.strip())
        if not choices:
            continue
        connector = compact(note[previous.end():match.start()]) if previous else ''
        if groups and connector in ('與', '及', '且', '以及', '並且'):
            groups[-1].append(choices)
        else:
            groups.append([choices])
        previous = match
    if '裂縫寬度' in note:
        groups.append([('裂縫',)])
    return groups


def keyword_score(note, text):
    canonical=lambda s:compact(s).replace('生鏽','生銹').replace('生锈','生銹')
    text=canonical(text)
    scores = []
    for group in keyword_groups(note):
        terms = [[len(canonical(word)) for word in choices if canonical(word) in text] for choices in group]
        if terms and all(terms):
            scores.append(sum(max(term) for term in terms))
    return max(scores) if scores else None


def aliases(note):
    words=list(dict.fromkeys(word for group in keyword_groups(note) for choices in group for word in choices))
    if any(word in words for word in ('生銹','生鏽','生锈')):words=list(dict.fromkeys(words+['生銹','生鏽','生锈']))
    return words
