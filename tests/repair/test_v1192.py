"""v11.92：指定主螢幕放哪一個滑軌；切換橋梁時照片資料夾在背景尋找、比對表延後排版。"""
from __future__ import annotations

import threading

import pytest
from PySide6.QtWidgets import QMenu

from bridgerepair.core import photo_roots
from bridgerepair.ui import detach_actions, photo_workers
from bridgerepair.ui.compare_view import CompareView
from bridgerepair.ui.detach_actions import TRACKS

from .test_ui import make_list, profile, pump  # noqa: F401


@pytest.fixture()
def window(tmp_path, profile):  # noqa: F811
    from bridgerepair.ui.main_window import RepairWindow
    from bridgerepair.ui.settings import Settings
    lst = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(lst)
    settings = Settings(list_path=str(lst), work_root=str(tmp_path / 'work'), site_visible=False, browser_visible=False)
    settings.saved = []
    settings.save = lambda *a, **k: settings.saved.append(settings.main_track)
    w = RepairWindow(settings, profile=profile, start_url=None)
    w.show()
    pump(60)
    yield w
    w.close()


def _choices(window):
    menu = QMenu()
    window._fill_detach_menu(menu)
    sub = next(a.menu() for a in menu.actions() if a.menu())
    return menu, [a for a in sub.actions() if not a.isSeparator()]


def test_choose_main_track(window):
    menu, acts = _choices(window)
    assert len(acts) == 6 and acts[-1].isChecked() and not window._detached
    acts[1].trigger()                                                           # 繪圖工作
    others = set(TRACKS) - {'draw'}
    assert window._active_track == 'draw' and set(window._detached) == others and window.settings.saved == ['draw']
    assert window._second_win.current_key() == 'compare' and not window._bridge_nav_wrap.isHidden()
    window.step_bridge(1)                                                       # 主視窗換橋，獨立視窗跟著換
    assert window.current.name in window._second_win.windowTitle()
    menu, acts = _choices(window)
    assert acts[1].isChecked() and not acts[-1].isChecked()
    for key in TRACKS:                                                          # 任何一項都能改當主螢幕
        window.choose_main_track(key)
        assert window._active_track == key and set(window._detached) == set(TRACKS) - {key}
    window.choose_main_track('')
    assert not window._detached and window._second_win is None and window.settings.main_track == ''


def test_main_track_restored_only_with_second_screen(window, monkeypatch):
    window.settings.main_track = 'draw'
    window._restore_main_track()
    assert not window._detached                                                 # 沒接副螢幕：維持單一視窗
    real = detach_actions.QGuiApplication

    class TwoScreens:
        screens = staticmethod(lambda: real.screens() * 2)
        primaryScreen = staticmethod(real.primaryScreen)
    monkeypatch.setattr(detach_actions, 'QGuiApplication', TwoScreens)
    window._restore_main_track()
    assert window._active_track == 'draw' and len(window._detached) == 4
    window.reattach_all()
    window.settings.main_track = '已不存在'
    window._restore_main_track()
    assert not window._detached


def test_refused_choice_is_not_remembered(window, monkeypatch):
    window.switch_workspace_track('budget')
    monkeypatch.setattr(window, '_leave_budget_page', lambda: False)             # 存檔失敗：留在原頁
    window.choose_main_track('draw')
    assert window._active_track == 'budget' and not window._detached and window.settings.main_track == ''


def test_photo_folder_search_does_not_block(tmp_path, monkeypatch):
    from bridgerepair.ui.photo_viewer import ShortcutPhotoExplorer
    for name in ('甲橋', '乙橋'):
        d = tmp_path / '北港' / name
        d.mkdir(parents=True)
        (d / 'a.jpg').write_bytes(b'x')
    ex = ShortcutPhotoExplorer()
    ex.show()
    ex.set_roots([str(tmp_path)])
    ex.set_bridge('甲橋')
    pump(300)
    assert ex._current_path.name == '甲橋' and len(ex.files) == 1
    gate, real, main, seen = threading.Event(), photo_roots.find_bridge_folders, threading.get_ident(), []

    def slow(*a, **k):
        seen.append(threading.get_ident())
        gate.wait(5)
        return real(*a, **k)
    monkeypatch.setattr(photo_workers.photo_roots, 'find_bridge_folders', slow)
    ex.set_bridge('乙橋')                                                        # 磁碟很慢：立即返回，且不留前一座橋的照片
    assert not ex.files and ex.list.count() == 0 and '尋找本橋資料夾中' in ex.bridge_label.text()
    pump(50)
    ex.set_bridge('甲橋')                                                        # 還沒找完又換橋：只採用最後一座
    gate.set()
    pump(400)
    assert main not in seen and ex._current_path.name == '甲橋' and [m.entry.name for m in ex.pinned_matches()] == ['甲橋']
    gate.clear()
    ex.set_bridge('乙橋')
    ex.go_up()                                                                  # 尋找途中自己點開別的資料夾：只釘選、不搶走
    here = ex._current_path
    gate.set()
    pump(400)
    assert ex._current_path == here and [m.entry.name for m in ex.pinned_matches()] == ['乙橋']
    ex.set_bridge('沒有這座橋')
    pump(400)
    assert '找不到本橋資料夾' in ex.bridge_label.text() and ex._current_path == here and ex.list.count()
    ex.close()


def test_compare_table_rendered_when_needed(monkeypatch):
    done = []
    real = CompareView.render
    monkeypatch.setattr(CompareView, 'render', lambda self, *a: (done.append(1), real(self, *a)))
    view = CompareView()
    done.clear()
    view.set_data(None, later=True)
    pump(120)
    assert not done                                                             # 沒有顯示：不排版
    view.show()
    assert len(done) == 1
    for _ in range(3):                                                          # 連續切換：只排版最後一次
        view.set_data(None, later=True)
    assert len(done) == 1
    pump(150)
    assert len(done) == 2 and not view._stale
    view.set_data(None)
    assert len(done) == 3
    view.close()
