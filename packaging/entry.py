"""公路橋梁維修設計助手的進入點（原始碼版：維修助手.vbs／維修助手.bat；封裝版：PyInstaller）。

- 啟動失敗：錯誤寫到 user_data\\log\\錯誤紀錄.txt，並跳出視窗說明（不會無聲閃退）。
- --self-test：只確認內嵌瀏覽器能啟動並載入頁面（建置時自動測試用），成功回傳 0。
"""
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

TITLE = '公路橋梁維修設計助手'


def app_dir():
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1]


def write_error(text):
    folder = app_dir() / 'user_data' / 'log'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / '錯誤紀錄.txt', 'a', encoding='utf-8') as handle:
            handle.write(f'\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n{text}\n')
    except OSError:
        pass
    return folder / '錯誤紀錄.txt'


def show_error(text):
    path = write_error(text)
    message = f'程式啟動發生錯誤，詳細內容已寫入：\n{path}\n\n請把這個檔案傳給維護人員。\n\n{text[-1500:]}'
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        QApplication.instance() or QApplication(sys.argv[:1])
        QMessageBox.critical(None, TITLE, message)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)
        except Exception:
            pass


def install_data():
    """建立使用者資料夾（workspace、output、user_data）。"""
    for name in ('workspace', 'output', 'user_data'):
        (app_dir() / name).mkdir(parents=True, exist_ok=True)


def self_test():
    """建置後自動測試：內嵌瀏覽器能啟動、載入頁面，且主視窗模組都已打包。"""
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtWebEngineWidgets import QWebEngineView      # 必須在建立 QApplication 之前匯入
    from PySide6.QtWidgets import QApplication
    import bridgerepair.ui.main_window  # noqa: F401
    import freetype  # noqa: F401  排版預覽的標楷體需要，漏包時不會報錯只會缺筆畫
    app = QApplication.instance() or QApplication(sys.argv[:1])
    view = QWebEngineView()
    result = {'ok': False}

    def finished(ok):
        result['ok'] = ok
        app.quit()
    view.loadFinished.connect(finished)
    QTimer.singleShot(0, lambda: view.setHtml('<html><body>self-test</body></html>', QUrl('about:blank')))
    QTimer.singleShot(60000, app.quit)
    app.exec()
    print('self-test', 'ok' if result['ok'] else 'failed', flush=True)
    return 0 if result['ok'] else 1


def missing_package_help(error):
    version = '.'.join(map(str, sys.version_info[:3]))
    return (f'\n\n【原始碼版缺少套件 {error.name}】目前使用的 Python 是 {version}（{sys.executable}）。\n'
            '請改雙擊「維修助手.bat」，畫面會顯示套件安裝的錯誤訊息。\n'
            '常見原因：Python 不是 3.12，或第一次安裝時網路中斷。\n'
            '處理方式：安裝 Python 3.12（勾選 Add to PATH）→ 刪除程式資料夾內的「.venv」資料夾 → 再雙擊「維修助手.bat」重新建立。')


def main():
    def hook(kind, value, trace):
        write_error(''.join(traceback.format_exception(kind, value, trace)))
        sys.__excepthook__(kind, value, trace)
    sys.excepthook = hook
    if not getattr(sys, 'frozen', False) and str(app_dir()) not in sys.path:
        sys.path.insert(0, str(app_dir()))
    if '--self-test' in sys.argv:
        try:
            return self_test()
        except BaseException:
            text = traceback.format_exc()
            write_error(text)
            print(text, flush=True)
            return 1
    try:
        install_data()
        os.chdir(app_dir())
        from bridgerepair.ui.main_window import main as run
        return run()
    except SystemExit:
        raise
    except ModuleNotFoundError as error:
        show_error(traceback.format_exc() + missing_package_help(error))
        return 1
    except BaseException:
        show_error(traceback.format_exc())
        return 1


if __name__ == '__main__':
    sys.exit(main())
