@echo off
rem MCSM 起動用。ダブルクリックで起動します(初回は自動でセットアップします)
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto run

echo MCSM の初回セットアップをしています。数分かかります...
py -3 -m venv .venv
if errorlevel 1 goto nopython
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -e ".[gui]"
if errorlevel 1 goto failed
rem 起動を速くするため、先にPythonファイルを変換しておく(失敗しても起動はできる)
".venv\Scripts\python.exe" -m compileall -q mcsm >nul 2>&1

:run
rem あとから増えた部品(QR コード・証明書)がなければ入れる
".venv\Scripts\python.exe" -c "import segno, cryptography, discord" >nul 2>&1 && goto start
echo MCSM の更新で増えた部品を入れています。少し待ってください...
".venv\Scripts\python.exe" -m pip install -q -e ".[gui]"
:start
start "" ".venv\Scripts\pythonw.exe" -m mcsm.app
exit /b 0

:nopython
echo.
echo Python が見つかりませんでした。python.org から Python 3.11 以上を入れてください。
echo (インストール時に「Add python.exe to PATH」にチェック)
pause
exit /b 1

:failed
if exist ".venv" rmdir /s /q ".venv"
echo.
echo セットアップに失敗しました。上のエラーをそのままコピーして共有してください。
pause
exit /b 1
