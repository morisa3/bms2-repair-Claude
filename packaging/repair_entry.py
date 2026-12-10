"""公路橋梁維修設計助手的進入點（原始碼版：維修助手.vbs／維修助手.bat；封裝版同 entry.py 作法）。

沿用 entry.py 的錯誤紀錄與資料夾初始化：啟動失敗時錯誤寫到 user_data\\log\\錯誤紀錄.txt 並跳出視窗說明。
"""
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry as base  # noqa: E402


def main():
    def hook(kind, value, trace):
        base.write_error(''.join(traceback.format_exception(kind, value, trace)))
        sys.__excepthook__(kind, value, trace)
    sys.excepthook = hook
    if not getattr(sys, 'frozen', False) and str(base.app_dir()) not in sys.path:
        sys.path.insert(0, str(base.app_dir()))
    if '--self-test' in sys.argv:
        return base.self_test()
    try:
        base.install_data()
        os.chdir(base.app_dir())
        from bridgerepair.ui.main_window import main as run
        return run()
    except SystemExit:
        raise
    except ModuleNotFoundError as error:
        base.show_error(traceback.format_exc() + base.missing_package_help(error))
        return 1
    except BaseException:
        base.show_error(traceback.format_exc())
        return 1


if __name__ == '__main__':
    sys.exit(main())
