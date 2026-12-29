@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 公路橋梁維修助手 - 打包執行檔

if not exist ".venv\Scripts\python.exe" (
    echo 第一次執行：建立 Python 環境，約需 1 到 3 分鐘...
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo 找不到 Python。請先安裝 Python 3.12（勾選 Add to PATH）後再執行。
    pause
    exit /b 1
)

echo 檢查套件與打包工具...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
if errorlevel 1 (
    echo 套件安裝失敗，請確認網路連線，並確認 Python 是 3.12 後再試一次。
    ".venv\Scripts\python.exe" --version
    pause
    exit /b 1
)

".venv\Scripts\python.exe" packaging\build_local.py
if errorlevel 1 (
    echo.
    echo 打包沒有完成，原因如上。
    pause
    exit /b 1
)
if not "%CI%"=="true" start "" "%~dp0release"
pause
