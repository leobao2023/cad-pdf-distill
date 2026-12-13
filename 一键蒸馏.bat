@echo off
setlocal
chcp 65001 >nul
set "distill_mode="
if "%~1"=="" set "distill_mode=--interactive"
python -X utf8 -u "%~dp0scripts\distill.py" %distill_mode% %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
if "%result%"=="0" if not defined distill_mode pause
exit /b %result%
