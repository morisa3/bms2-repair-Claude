"""匯出前檢查：找出沒有畫進任何圖面的缺失（零 Qt 依賴）。須在建立 DXF（正式匯出或預覽）之後呼叫，依該次實際畫出的內容判斷。"""
from __future__ import annotations

from .annotations import DefectAnnotation, side_note_on_plan
from .cad import _state

NOT_DRAWN = 'not_drawn'     # 範圍與引線說明都沒有出現在圖面
NO_TEXT = 'no_text'         # 只畫了範圍，沒有引線說明（側面缺失的說明寫在下構平面圖）


def missing_annotations(anns: list[DefectAnnotation]) -> list[tuple[DefectAnnotation, str]]:
    """[(標註, 原因)]；側面缺失只在平面圖寫說明、未插入側視圖者視為已出圖。"""
    out = []
    for a in anns or []:
        if a.id in _state.ANN_TEXT:
            continue
        out.append((a, NO_TEXT if a.id in _state.ANN_DRAWN else NOT_DRAWN))
    return out


def missing_drawing_hint(ann: DefectAnnotation, why: str, drawing: str) -> str:
    """要補勾選哪一張圖面；drawing＝標註所在圖面名稱。"""
    if side_note_on_plan(ann):
        plan = f'S{max(1, int(ann.span_index or 1))} 下構平面圖'
        return plan if why == NO_TEXT else f'{plan}（或{drawing}）'
    grp = ann.output_group.strip()
    return f'{drawing}（分組：{grp}）' if grp and grp not in drawing else drawing
