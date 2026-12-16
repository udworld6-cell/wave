@echo off
rem WAVE launcher for Windows. Double-click this file.
setlocal
cd /d "%~dp0"

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,6) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info>=(3,6) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  python3 -c "import sys; sys.exit(0 if sys.version_info>=(3,6) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=python3"
)

if not defined PY (
  echo.
  echo WAVE needs Python 3.6 or newer, and Python is not on this PC.
  echo.
  echo How to install Python 3 on Windows:
  echo   1. Open https://www.python.org/downloads/windows/
  echo   2. Download the latest Python 3 installer.
  echo   3. Run it and tick "Add Python to PATH".
  echo   4. Close this window, then run wave.cmd again.
  echo.
  echo WAVE did not install anything by itself.
  echo.
  pause
  exit /b 1
)

%PY% -m wave %*
echo.
pause
endlocal
