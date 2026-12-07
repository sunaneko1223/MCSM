@echo off
rem MCSM が起動しないときの確認用。エラーの内容をこの窓に表示します
cd /d "%~dp0"
".venv\Scripts\python.exe" -m mcsm.app
echo.
echo この窓の内容をコピーして伝えてください。
pause
