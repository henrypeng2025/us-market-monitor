@echo off
cd /d "%~dp0"
echo.
echo This deletes ALL Norgate data and Norgate-derived daily results stored by this program
echo (folder backtest\.cache). The summary results folder is kept.
echo Use this when your Norgate subscription ends.
echo.
choice /M "Delete now"
if errorlevel 2 exit /b 0
if exist "backtest\.cache" rmdir /s /q "backtest\.cache"
if exist "backtest\.cache" (
  echo [X] Could not delete backtest\.cache. Close any program using it and try again.
) else (
  echo Done. Norgate data deleted from this folder.
)
pause
