@echo off
rem WAVE launcher with a mode chooser. Double-click this file.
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
  echo   4. Close this window, then run run.bat again.
  echo.
  echo WAVE did not install anything by itself.
  echo.
  pause
  exit /b 1
)

%PY% -c "from wave import cli" >nul 2>nul
if errorlevel 1 (
  echo.
  echo WAVE could not start: the wave program folder is missing or broken.
  echo Keep run.bat in the WAVE folder, next to the wave folder.
  echo.
  pause
  exit /b 1
)

echo.
echo How do you want to run WAVE?  1) CLI  2) GUI
set "MODE="
set /p "MODE=Press 1 or 2: "
set "MODE=%MODE: =%"
if "%MODE%"=="1" (
  %PY% -m wave %*
) else if "%MODE%"=="2" (
  %PY% -m wave gui %*
) else (
  echo Please press 1 or 2. WAVE did not start.
)
echo.
pause
endlocal
