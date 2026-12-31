"""測試共用設定：防止測試被「沒人回應的對話框」卡住。

Qt 對話框（QMessageBox、QDialog.exec）會等人按按鈕；測試中忘了替換時整套測試會卡死不動。
每個測試期間每 0.5 秒檢查一次：同一個對話框開超過 DIALOG_LIMIT 秒就自動關閉，並讓這個測試失敗、列出對話框標題。
pytest-timeout（requirements-dev）另外限制單項測試最長時間，萬一還是卡住也會印出卡住的位置後結束。
"""
import time

import pytest

DIALOG_LIMIT = 20


@pytest.fixture(autouse=True)
def _own_repair_types_file(tmp_path_factory, monkeypatch):
    """缺失樣態設定檔改用暫存位置，不讀寫使用者自己的 user_data。"""
    from bridgerepair.core import repair_type_store
    monkeypatch.setattr(repair_type_store, 'OPTIONS_FILE', tmp_path_factory.mktemp('types') / 'repair_types.json')
    from bridgerepair.core.budget import breakdown
    monkeypatch.setattr(breakdown, '_USER', [])
    from bridgerepair.core import title_frame                       # 不使用本機 cad\ 內的公司圖框，也不寫入快取
    monkeypatch.setattr(title_frame, 'FRAME_DIR', tmp_path_factory.mktemp('frames') / 'cad')
    monkeypatch.setattr(title_frame, 'CACHE', tmp_path_factory.mktemp('frames') / 'cache')
    from bridgerepair.core import counties, note_modules
    monkeypatch.setattr(note_modules, 'MODULES_FILE', tmp_path_factory.mktemp('notes') / 'note_modules.json')
    from bridgerepair.core import std_sheets
    monkeypatch.setattr(std_sheets, 'USER_DIR', tmp_path_factory.mktemp('std') / '標準圖檔')
    monkeypatch.setattr(counties, 'USER_DIR', tmp_path_factory.mktemp('counties') / '縣市範本')
    from bridgerepair.core.budget import xlsx_tools
    monkeypatch.setattr(xlsx_tools, 'MACRO_FILE', tmp_path_factory.mktemp('macros') / 'budget_macros.bin')


@pytest.fixture(autouse=True)
def _close_stuck_dialogs():
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog
    except ImportError:
        yield
        return
    if QApplication.instance() is None:
        yield
        return
    stuck, opened = [], {}

    def check():
        widget = QApplication.activeModalWidget()
        if widget is None:
            opened.clear()
            return
        since = opened.setdefault(id(widget), time.monotonic())
        if time.monotonic() - since > DIALOG_LIMIT:
            stuck.append(f'{type(widget).__name__}「{widget.windowTitle()}」')
            opened.pop(id(widget), None)
            widget.reject() if isinstance(widget, QDialog) else widget.close()

    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(500)
    yield
    timer.stop()
    if stuck:
        pytest.fail('測試開出了沒有人回應的對話框（已自動關閉）：' + '、'.join(stuck) + '；請在測試中替換這個對話框')
