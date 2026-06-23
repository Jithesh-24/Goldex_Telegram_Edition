@echo off
REM ===========================================================================
REM  GOLDEX  -  Telegram SIGNAL edition   ::   double-click to run
REM ===========================================================================
REM  Throws ONE best signal at a time to Telegram for MANUAL trading.
REM  Places NO orders. Shares the same bot token + roster as the auto-trader,
REM  but keeps its own separate logs (data/logs/signal/...).
REM
REM  NOTE: do not run this AND start_bot.bat on the SAME Telegram token at the
REM  same moment unless you gave the auto-trader a different token.
REM ===========================================================================
setlocal
title GOLDEX - Telegram signal edition
cd /d "%~dp0"
set "TOKEN_FILE=%~dp0bot\.telegram_token"

echo(
echo  ============================================================
echo    GOLDEX  -  Telegram SIGNAL edition  (manual trading)
echo  ============================================================
echo(
echo   CHECKLIST before it starts:
echo     [1]  MetaTrader 5 is OPEN and logged into an account
echo     [2]  The traded symbols are visible in Market Watch
echo(
echo   This sends you the single highest-confidence setup at a time.
echo   The next signal arrives only after the current one resolves.
echo   It places NO orders - you trade the signal manually.
echo(

REM --- token: use window var, else saved file, else ask once ----------------
if not "%TELEGRAM_BOT_TOKEN%"=="" goto have_token
if exist "%TOKEN_FILE%" set /p TELEGRAM_BOT_TOKEN=<"%TOKEN_FILE%"
if not "%TELEGRAM_BOT_TOKEN%"=="" (
    echo   Telegram token: loaded from memory  ^(bot\.telegram_token^).
    goto have_token
)
echo   First run on this PC - paste your Telegram bot token below.
echo   ^(Get it from @BotFather. It looks like 1234:AbCd...^)
echo(
set /p TELEGRAM_BOT_TOKEN=Token:
if "%TELEGRAM_BOT_TOKEN%"=="" goto no_token
> "%TOKEN_FILE%" echo %TELEGRAM_BOT_TOKEN%
echo   Saved. You won't be asked again on this PC.

:have_token
where python >nul 2>nul
if errorlevel 1 (
    echo(
    echo   [X] Python was not found. Install Python 3.11+ from
    echo       https://www.python.org/downloads/  ^(tick "Add Python to PATH"^).
    echo(
    pause
    exit /b 1
)

echo(
echo  ------------------------------------------------------------
echo   Starting GOLDEX signal edition...   ^(Ctrl+C to stop^)
echo  ------------------------------------------------------------
echo(
python -m bot.run --signal

echo(
echo  ------------------------------------------------------------
echo   GOLDEX signal edition has stopped.
pause
endlocal
exit /b 0

:no_token
echo(
echo   No token entered - nothing to start. Re-run when you have it.
pause
exit /b 1
