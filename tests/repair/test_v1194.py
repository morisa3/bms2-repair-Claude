"""v11.94：上方兩排固定位置（切換功能時按鈕不移動）；從上方換橋時不遺失未儲存的修改。"""
from __future__ import annotations

from PySide6.QtCore import QPoint

from bridgerepair.ui.detach_actions import TRACKS

from .test_ui import profile, pump  # noqa: F401
from .test_v1192 import window  # noqa: F401


def test_top_buttons_do_not_move(window):  # noqa: F811
    fixed = [*window.rail_btns.values(), window.list_btn, window._prev_bridge_btn, window.bridge_box, window._next_bridge_btn,
             window.detach_btn, window.theme_toggle, window.settings_btn, window.mode_online_btn, window.mode_offline_btn]
    for width in (1100, 1900):
        window.resize(width, 900)
        seen = set()
        for key in TRACKS:
            window.switch_workspace_track(key)
            pump(30)
            assert all(w.isVisible() for w in fixed)
            seen.add(tuple((w.mapTo(window, QPoint(0, 0)).x(), w.mapTo(window, QPoint(0, 0)).y()) for w in fixed))
        assert len(seen) == 1
    x = window.mode_online_btn.mapTo(window, QPoint(0, 0)).x()
    window.set_work_mode(True)
    pump(30)
    assert window.mode_online_btn.mapTo(window, QPoint(0, 0)).x() == x


def test_pick_bridge_asks_before_losing_edits(window, monkeypatch):  # noqa: F811
    first, answers = window.current, [False, True]
    monkeypatch.setattr(window.overview_panel, '_confirm_discard_if_dirty', lambda: answers.pop(0))
    window.step_bridge(1)                                                       # 取消：留在原本的橋
    assert window.current is first and window.bridges[window.bridge_box.currentIndex()] is first
    window.step_bridge(1)
    assert window.current is not first and not answers
