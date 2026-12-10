@echo off
chcp 65001 >nul
rem 封裝前在本機跑全套測試（含畫面測試與 fixtures\private 真實橋梁資料測試；雲端 CI 沒有這些資料會略過）
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (set PY=.venv\Scripts\python.exe) else (set PY=python)
%PY% -m pip install -q -r requirements-dev.txt
%PY% -m pytest -q -p no:cacheprovider -ra
echo.
echo 上方「skipped」若列出 fixtures\private：請確認真實橋梁資料已放在 fixtures\private。
pause
