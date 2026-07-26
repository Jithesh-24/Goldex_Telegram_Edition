@echo off
REM ===========================================================================
REM  GOLDEX  -  multi-symbol multi-timeframe AUTO-TRADER   ::   double-click to run
REM ===========================================================================
REM  Launch = it starts trading.  Close this window = it stops.
REM  NO Telegram, no token, no remote control - fully autonomous.
REM  (For manual signals on Telegram instead, run start_bot_telegram.bat.)
REM
REM  Before you start:
REM    1) Open MetaTrader 5 and log into the account you want it to trade.
REM    2) Enable "Algo Trading" in MT5 (toolbar button must be green).
REM    3) Make sure the traded symbols are visible in Market Watch.
REM ===========================================================================
setlocal
title GOLDEX - auto-trader (Multi-TF)
cd /d "%~dp0"

echo(
echo  ============================================================
echo    GOLDEX  -  multi-symbol multi-timeframe AUTO-TRADER
echo  ============================================================
echo(
echo   CHECKLIST:
echo     [1]  MT5 is OPEN and logged into the account to trade
echo     [2]  "Algo Trading" is ENABLED (green) in MT5
echo     [3]  Traded symbols are visible in Market Watch
echo(
echo   This places REAL orders on that account and logs to
echo   data\logs\live\<account>\ . It needs NO Telegram token.
echo(

where python >nul 2>nul
if errorlevel 1 (
    echo   [X] Python was not found. Install Python 3.11+ from
    echo       https://www.python.org/downloads/  ^(tick "Add Python to PATH"^).
    echo(
    pause
    exit /b 1
)

echo  ------------------------------------------------------------
echo   Starting auto-trader...   it trades until you close this window
echo  ------------------------------------------------------------
echo(
python -m bot.run --multi --live

echo(
echo  ------------------------------------------------------------
echo   Auto-trader has stopped.
pause
endlocal
exit /b 0
