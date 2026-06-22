@echo off
REM ===========================================================================
REM  GOLDEX  -  XAUUSD Telegram signal bot   ::   double-click this file to run
REM ===========================================================================
REM  You do NOT need to know any code. Just:
REM    1) Open MetaTrader 5 and log into your gold account.
REM    2) Double-click this file.
REM  The bot remembers your Telegram token after the first time, so you will
REM  only ever be asked for it once on this PC.
REM ===========================================================================
setlocal
title GOLDEX - XAUUSD signal bot
cd /d "%~dp0"
set "TOKEN_FILE=%~dp0bot\.telegram_token"

echo(
echo  ============================================================
echo    GOLDEX  -  XAUUSD Telegram signal bot
echo  ============================================================
echo(
echo   CHECKLIST before it starts:
echo     [1]  MetaTrader 5 is OPEN and logged into your gold account
echo     [2]  The gold symbol ^(GOLD.i#^) is visible in Market Watch
echo(
echo   You do not need a chart window open. The bot reads closed M5
echo   bars and the live spread straight from MT5, and reports its
echo   connection + symbol status the moment it starts.
echo(

REM --- Step 1: token already set for this window? use it ---------------------
if not "%TELEGRAM_BOT_TOKEN%"=="" goto have_token

REM --- Step 2: saved from a previous run? load it ----------------------------
if exist "%TOKEN_FILE%" set /p TELEGRAM_BOT_TOKEN=<"%TOKEN_FILE%"
if not "%TELEGRAM_BOT_TOKEN%"=="" (
    echo   Telegram token: loaded from memory  ^(bot\.telegram_token^).
    goto have_token
)

REM --- Step 3: first run on this PC - ask once, then remember ----------------
echo   First run on this PC - paste your Telegram bot token below.
echo   ^(Get it from @BotFather in Telegram. It looks like 1234:AbCd...^)
echo(
set /p TELEGRAM_BOT_TOKEN=Token:
if "%TELEGRAM_BOT_TOKEN%"=="" goto no_token
> "%TOKEN_FILE%" echo %TELEGRAM_BOT_TOKEN%
echo   Saved. You won't be asked again on this PC.
echo   ^(To change it later: delete bot\.telegram_token and re-run this file.^)

:have_token
REM --- Is Python installed? --------------------------------------------------
where python >nul 2>nul
if errorlevel 1 (
    echo(
    echo   [X] Python was not found on this PC.
    echo       Install Python 3.11+ from https://www.python.org/downloads/
    echo       and tick "Add Python to PATH" during setup, then re-run this file.
    echo(
    pause
    exit /b 1
)

echo(
echo   Starting GOLDEX...   ^(close this window or press Ctrl+C to stop^)
echo  ------------------------------------------------------------
echo(
python -m bot.run

echo(
echo  ------------------------------------------------------------
echo   GOLDEX has stopped.
pause
endlocal
exit /b 0

:no_token
echo(
echo   No token entered - nothing to start. Re-run when you have it.
pause
exit /b 1
