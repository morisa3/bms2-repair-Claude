"""v11.94～11.95：上方兩排固定位置（切換功能時按鈕不移動）；從上方換橋時不遺失未儲存的修改。"""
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


def _left(w, window):  # noqa: F811
    return w.mapTo(window, QPoint(0, 0)).x()


def test_actions_in_second_row(window):  # noqa: F811
    """每個功能的按鈕都在第二排同一位置開始；移到獨立視窗時跟著走，收回後回到第二排。"""
    window.resize(1900, 900)
    for key in TRACKS:
        window.switch_workspace_track(key)
        pump(30)
        bar = window.action_bar_of(key)
        assert window.action_slot.currentWidget() is bar and bar.isVisible() and bar.height() == 30
        assert not bar.folded
    window.switch_workspace_track('compare')
    bar = window.compare.action_bar
    window.detach_track('compare')
    pump(30)
    assert bar.window() is window._second_win and bar.isVisible() and window.action_slot.currentWidget() is window.action_bar_of(window._active_track)
    window.reattach_track('compare')
    window.switch_workspace_track('compare')
    assert bar.window() is window and window.action_slot.currentWidget() is bar and bar.isVisible()
    window.detach_track('basic')                                                # 基本資料移出後，製圖區單獨顯示
    window.switch_workspace_track('draw')
    pump(30)
    assert window.overview_panel.action_bar.window() is window._second_win and window.overview_panel.section_diagram.action_bar.isVisible()


def test_narrow_window_folds_into_menu(window):  # noqa: F811
    sd = window.overview_panel.section_diagram
    bar = sd.action_bar
    window.switch_workspace_track('draw')
    window.resize(1000, 800)
    pump(50)
    assert window.width() == 1000 and sd.history_btn in bar.folded and sd.annotate_btn not in bar.folded and not sd.history_btn.isHidden()
    assert bar.more_btn.x() >= 0 and bar.more_btn.geometry().right() < bar.width()
    got = []
    sd.history_requested.disconnect()
    sd.history_requested.connect(lambda: got.append(1))
    bar._fill_menu()
    acts = {a.text(): a for a in bar.more_btn.menu().actions()}
    next(a for t, a in acts.items() if '歷史操作紀錄' in t).trigger()
    assert got
    window.resize(1900, 800)
    pump(50)
    assert not bar.folded and bar.more_btn.x() < 0


def test_folded_combo_and_checkbox():
    from PySide6.QtWidgets import QCheckBox, QComboBox, QPushButton, QVBoxLayout, QWidget

    from bridgerepair.ui.action_bar import ActionBar
    page = QWidget()
    bar = ActionBar(QVBoxLayout(page))
    box, chk, off, main = QComboBox(), QCheckBox('同步'), QPushButton('停用'), QPushButton('主要')
    box.addItems(['甲', '乙', '丙'])
    box.model().item(2).setEnabled(False)
    off.setEnabled(False)
    bar.add(box, chk, off, keep=1)
    bar.add(main, keep=9)
    page.resize(120, 80)
    page.show()
    pump(20)
    assert bar.folded == [box, chk, off] and all(w.geometry().right() < 0 for w in bar.folded) and main.x() == 0      # 收起的不留在列上
    bar._fill_menu()
    sub, sync, no = bar.more_btn.menu().actions()
    picked = []
    box.activated.connect(picked.append)
    assert [a.isEnabled() for a in sub.menu().actions()] == [True, True, False] and not no.isEnabled()
    sub.menu().actions()[1].trigger()
    sync.trigger()
    assert box.currentText() == '乙' and picked == [1] and chk.isChecked()
    chk.hide()                                                                  # 各頁自己隱藏的不列入
    pump(20)
    assert bar.folded == [box, off]
    bar.drop(off)
    assert off not in bar.folded or bar.keep_of(off) == 5
    page.close()
