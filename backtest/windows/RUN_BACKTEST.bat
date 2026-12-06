@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY set "PY=python"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) and sys.maxsize > 2**32 else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] Python 3.10 or newer, 64-bit, was not found. See README.txt, step 1.
  echo.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up a private Python environment in this folder. This takes a few minutes.
  %PY% -m venv .venv
  if errorlevel 1 goto fail
)
echo Checking required packages...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements-local.txt
if errorlevel 1 goto fail
echo.
".venv\Scripts\python.exe" -m backtest.local %*
echo.
pause
exit /b 0
:fail
echo.
echo [X] Setup failed. Take a screenshot of this window and send it to Claude.
pause
exit /b 1
