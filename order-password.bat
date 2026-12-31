@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>nul || set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
"%PY%" trade.py --real --cloud --setpin
pause
