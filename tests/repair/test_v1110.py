"""v11.10：舊式穿透式護欄細部的標註示意圖。"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from bridgerepair.ui.railing_editor import RailingEditor


@pytest.fixture
def ed():
    app = QApplication.instance() or QApplication([])
    e = RailingEditor()
    e._keep = app
    e.resize(600, 460)
    return e


def test_guide_shows_positions_before_anything_is_filled(ed):
    lab = ed.guide.labels
    assert lab['基座'] == '基座高 ？' and lab['上橫柱'] == '上橫柱高 ？' and lab['橋名柱寬'] == '橋名柱寬（不畫）' and lab['護欄寬'] == '護欄寬 ？'
    assert not ed.guide.grab().isNull()


@pytest.mark.parametrize('text,want', [
    ('橫柱高=24/18', {'上橫柱': '上橫柱高 24', '下橫柱': '下橫柱高 18'}),
    ('橫柱高=20', {'上橫柱': '上橫柱高 20', '下橫柱': '下橫柱高 20'}),
    ('橫柱高=24/', {'上橫柱': '上橫柱高 24', '下橫柱': '下橫柱高 ？'}),
    ('基座=0；立柱數=8,10,8', {'基座': '無基座', '立柱數': '立柱數量 8,10,8 支（每跨單側）'}),
    ('橋名柱=60x115；凸出=8', {'橋名柱寬': '橋名柱寬 60', '橋名柱高': '橋名柱高 115', '凸出': '立柱凸出 8'}),
    ('橋名柱=60', {'橋名柱寬': '橋名柱寬 60'}),
])
def test_guide_labels_follow_fields(ed, text, want):
    ed.set_text(text)
    ed.set_context(0.85, 0.40, [(1, 10.0)])
    assert {k: ed.guide.labels[k] for k in want} == want
    assert ed.guide.labels['護欄高'] == '護欄高 85' and ed.guide.labels['護欄寬'] == '護欄寬 40'
    for front in range(2):
        for inner in range(3):
            ed.front_box.setCurrentIndex(front)
            ed.inner_box.setCurrentIndex(inner)
            ed.end_box.setCurrentIndex(inner % 2)
            assert not ed.guide.grab().isNull()


def test_focused_field_is_highlighted(ed):
    for key, marks in (('橫柱高', {'上橫柱', '下橫柱'}), ('橋名柱', {'橋名柱寬', '橋名柱高'}), ('基座', {'基座'}), ('立柱數', {'立柱數'}), ('立柱寬', {'立柱寬'}), ('凸出', {'凸出'})):
        ed.eventFilter(ed.edits[key], QEvent(QEvent.Type.FocusIn))
        assert {k for k in ed.guide.labels if ed.guide._style(k)[1]} == marks
    ed.eventFilter(ed.edits['凸出'], QEvent(QEvent.Type.FocusOut))
    assert not any(ed.guide._style(k)[1] for k in ed.guide.labels)
