@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  echo Python 3 was not found. Install Python 3.10 or newer, then run this again.
  pause
  exit /b 1
)
%PY% server.py --open --lan
if errorlevel 1 pause
