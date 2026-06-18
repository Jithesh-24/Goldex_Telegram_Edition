@echo off
setlocal
title GOLDEX - XAUUSD signal bot
cd /d "%~dp0"
set "TOKEN_FILE=%~dp0phase3_bot\.telegram_token"

echo ============================================================
echo   GOLDEX - XAUUSD Telegram signal bot
echo ============================================================
echo.
echo  Before continuing, make sure:
echo    1. MetaTrader 5 is OPEN and logged into your gold account
echo    2. The gold symbol ^(GOLD.i#^) is in Market Watch
echo.
echo  Note: the bot reads CLOSED M5 bars + the live spread straight
echo  from MT5 via its API. You do NOT need a chart window open - it
echo  reports the connection and symbol status the moment it starts,
echo  and times every decision to the M5 bar close, not the PC clock.
echo.

REM --- 1) token already in the environment? use it -----------------------
if not "%TELEGRAM_BOT_TOKEN%"=="" goto have_token

REM --- 2) saved from a previous launch? load it --------------------------
if exist "%TOKEN_FILE%" set /p TELEGRAM_BOT_TOKEN=<"%TOKEN_FILE%"
if not "%TELEGRAM_BOT_TOKEN%"=="" (
    echo Using saved Telegram token ^(phase3_bot\.telegram_token^).
    goto have_token
)

REM --- 3) first time: prompt once, then remember it ----------------------
set /p TELEGRAM_BOT_TOKEN=Paste your Telegram bot token:
if "%TELEGRAM_BOT_TOKEN%"=="" goto no_token
> "%TOKEN_FILE%" echo %TELEGRAM_BOT_TOKEN%
echo Token saved - you won't be asked again on this PC.
echo ^(To change it later, delete phase3_bot\.telegram_token and re-run.^)

:have_token
REM --- Python check ------------------------------------------------------
where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo  Python was not found on PATH. Install Python 3.11+ and re-run.
    pause
    exit /b 1
)

echo.
echo  Starting GOLDEX...  ^(press Ctrl+C to stop^)
echo.
python -m phase3_bot.run

echo.
echo  GOLDEX stopped.
pause
endlocal
exit /b 0

:no_token
echo.
echo  No token provided - exiting.
pause
exit /b 1
